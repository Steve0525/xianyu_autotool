import json
import re
import sys
import urllib.request
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND = "tblYdrsbDiXLrkhy"
INBOUND = "tblVxO6jdNT9Q25Z"
SKU = "tblEuHjWUyEMAlmP"


def field_by_name(fields, name):
    return next((f for f in fields if f.get("field_name") == name), None)


def fid(fields, name):
    field = field_by_name(fields, name)
    if not field:
        raise RuntimeError(f"Missing field: {name}")
    return field["field_id"]


def ensure_field(table_id, fields, field_name, field_type, property_=None):
    field = field_by_name(fields, field_name)
    if field:
        return field
    body = {"field_name": field_name, "type": field_type}
    if property_:
        body["property"] = property_
    data = request_json("POST", f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields", body=body)
    field = data.get("field") or data
    fields.append(field)
    print(f"已新增字段：{field_name}")
    return field


def link_ids(value):
    ids = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                ids.extend(item.get("record_ids") or [])
    elif isinstance(value, dict):
        ids.extend(value.get("record_ids") or [])
    return ids


def text_value(value):
    if value is None:
        return ""
    if isinstance(value, list):
        return " ".join(text_value(v) for v in value).strip()
    if isinstance(value, dict):
        for key in ("text", "name", "value", "number"):
            if key in value:
                return text_value(value[key])
        return json.dumps(value, ensure_ascii=False)
    return str(value).strip()


def norm(s):
    return re.sub(r"\s+", "", (s or "").lower())


def batch_update(table_id, updates, label, chunk_size=500):
    for start in range(0, len(updates), chunk_size):
        chunk = updates[start : start + chunk_size]
        request_json("POST", f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/records/batch_update", body={"records": chunk})
        print(f"{label} {min(start + chunk_size, len(updates))}/{len(updates)}")


def option_maps(fields):
    maps = {}
    for field in fields:
        name = field.get("field_name")
        opts = (field.get("property") or {}).get("options") or []
        m = {}
        for opt in opts:
            if opt.get("id") and opt.get("name"):
                m[opt["id"]] = opt["name"]
                m[opt["id"].lower()] = opt["name"]
        if name and m:
            maps[name] = m
    return maps


def add_lookup_option_maps(maps, fields):
    for field in fields:
        name = field.get("field_name")
        prop = field.get("property") or {}
        target_table = prop.get("target_table") or (prop.get("filter_info") or {}).get("target_table")
        target_field = prop.get("target_field")
        if not name or not target_table or not target_field:
            continue
        target_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{target_table}/fields?page_size=100")
        source = next((f for f in target_fields if f.get("field_id") == target_field or f.get("field_name") == target_field), None)
        if not source:
            continue
        sm = option_maps([source])
        if sm:
            maps[name] = next(iter(sm.values()))


def field_text(record, field_name, maps):
    raw = (record.get("fields") or {}).get(field_name)
    fmap = maps.get(field_name) or {}
    if isinstance(raw, list):
        return " ".join(field_text({"fields": {field_name: v}}, field_name, maps) for v in raw).strip()
    txt = text_value(raw)
    return fmap.get(txt, fmap.get(txt.lower(), txt)).strip()


def main():
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    inbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/fields?page_size=100")
    sku_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU}/fields?page_size=100")
    ensure_field(OUTBOUND, outbound_fields, "出库标准SKU_ID", 1)
    ensure_field(OUTBOUND, outbound_fields, "批次标准SKU_ID", 1)
    ensure_field(OUTBOUND, outbound_fields, "批次SKU一致性", 1)

    out_maps = option_maps(outbound_fields)
    sku_maps = option_maps(sku_fields)
    add_lookup_option_maps(out_maps, outbound_fields)
    add_lookup_option_maps(sku_maps, sku_fields)

    sku_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU}/records?page_size=500")
    sku_key = {}
    for rec in sku_records:
        f = rec.get("fields") or {}
        if text_value(f.get("SKU状态")) == "已合并停用":
            continue
        name = field_text(rec, "货品名称", sku_maps)
        activity = field_text(rec, "活动/快闪店名称", sku_maps)
        role = field_text(rec, "角色", sku_maps)
        for key in [(norm(name), norm(activity), norm(role)), (norm(name), norm(activity), "")]:
            sku_key.setdefault(key, []).append(rec["record_id"])

    inbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500")
    inbound_sku = {r["record_id"]: (link_ids((r.get("fields") or {}).get("标准SKU")) or [""])[0] for r in inbound_records}

    out_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    updates = []
    unresolved = 0
    for rec in out_records:
        f = rec.get("fields") or {}
        name = field_text(rec, "商品名称", out_maps)
        activity = field_text(rec, "活动/快闪店名称", out_maps)
        role = field_text(rec, "角色", out_maps)
        candidates = []
        for key in [(norm(name), norm(activity), norm(role)), (norm(name), norm(activity), "")]:
            candidates.extend(sku_key.get(key) or [])
        candidates = list(dict.fromkeys(candidates))
        out_sku = candidates[0] if len(candidates) == 1 else ""
        if not out_sku:
            unresolved += 1
        batch_ids = link_ids(f.get("出库批次"))
        batch_sku = inbound_sku.get(batch_ids[0], "") if batch_ids else ""
        consistency = ""
        if not batch_ids:
            consistency = "未选择出库批次"
        elif out_sku and batch_sku and out_sku == batch_sku:
            consistency = "一致"
        elif out_sku and batch_sku:
            consistency = "不一致"
        else:
            consistency = "无法判断"
        updates.append(
            {
                "record_id": rec["record_id"],
                "fields": {
                    "出库标准SKU_ID": out_sku,
                    "批次标准SKU_ID": batch_sku,
                    "批次SKU一致性": consistency,
                },
            }
        )

    if updates:
        batch_update(OUTBOUND, updates, "已更新SKU比较辅助字段")

    # Update formula to compare helper text fields.
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    batch = fid(outbound_fields, "出库批次")
    remaining = fid(outbound_fields, "批次剩余数量")
    consistency = fid(outbound_fields, "批次SKU一致性")
    alert = field_by_name(outbound_fields, "批次异常提示")
    formula = f"IF(ISBLANK(bitable::$table[{OUTBOUND}].$field[{batch}]),\"未选择出库批次\",IF(bitable::$table[{OUTBOUND}].$field[{consistency}]=\"不一致\",\"SKU与出库批次不一致\",IF(bitable::$table[{OUTBOUND}].$field[{remaining}]<0,\"该批次已被超额出库\",\"正常\")))"
    if alert:
        request_json(
            "PUT",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields/{alert['field_id']}",
            body={"field_name": "批次异常提示", "type": 20, "property": {"formula_expression": formula, "formatter": ""}},
        )
        print("已更新批次异常提示公式")
    print(json.dumps({"outbound_records": len(out_records), "unresolved_outbound_sku": unresolved}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
