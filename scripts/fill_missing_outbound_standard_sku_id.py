import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND = "tblYdrsbDiXLrkhy"
INBOUND = "tblVxO6jdNT9Q25Z"
SKU = "tblEuHjWUyEMAlmP"


def text_value(value):
    if value is None:
        return ""
    if isinstance(value, list):
        return " ".join(text_value(item) for item in value).strip()
    if isinstance(value, dict):
        for key in ("text", "name", "value", "number"):
            if key in value:
                return text_value(value[key])
        return json.dumps(value, ensure_ascii=False)
    return str(value).strip()


def link_ids(value):
    ids = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                ids.extend(item.get("record_ids") or [])
    elif isinstance(value, dict):
        ids.extend(value.get("record_ids") or [])
    return ids


def first_link_id(value):
    ids = link_ids(value)
    return ids[0] if ids else ""


def option_maps(fields):
    maps = {}
    for field in fields:
        name = field.get("field_name")
        options = (field.get("property") or {}).get("options") or []
        if not name or not options:
            continue
        maps[name] = {option["id"]: option["name"] for option in options if option.get("id") and option.get("name")}
        maps[name].update({option["id"].lower(): option["name"] for option in options if option.get("id") and option.get("name")})
    return maps


def add_lookup_option_maps(maps, fields):
    for field in fields:
        name = field.get("field_name")
        prop = field.get("property") or {}
        target_table = prop.get("target_table") or (prop.get("filter_info") or {}).get("target_table")
        target_field = prop.get("target_field")
        if not name or not target_table or not target_field:
            continue
        try:
            target_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{target_table}/fields?page_size=100")
        except Exception:
            continue
        source = next((item for item in target_fields if item.get("field_id") == target_field), None)
        if not source:
            continue
        source_maps = option_maps([source])
        if source_maps:
            maps[name] = next(iter(source_maps.values()))


def field_text(record, field_name, maps):
    raw = (record.get("fields") or {}).get(field_name)
    fmap = maps.get(field_name) or {}
    if isinstance(raw, list):
        return " ".join(field_text({"fields": {field_name: item}}, field_name, maps) for item in raw).strip()
    raw_text = text_value(raw)
    return fmap.get(raw_text, fmap.get(raw_text.lower(), raw_text)).strip()


def norm(value):
    return re.sub(r"\s+", "", (value or "").lower())


def sku_status(record, maps):
    status = field_text(record, "SKU状态", maps)
    return status


def canonical_sku_id(record, maps):
    merge_to = first_link_id((record.get("fields") or {}).get("合并至SKU"))
    status = sku_status(record, maps)
    if merge_to and status in {"已合并停用", "停用", "已停用"}:
        return merge_to
    return record["record_id"]


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row.keys()}) or ["empty"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def batch_update(updates):
    for start in range(0, len(updates), 500):
        chunk = updates[start : start + 500]
        request_json("POST", f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records/batch_update", body={"records": chunk})
        print(f"Updated SKU IDs: {min(start + 500, len(updates))}/{len(updates)}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    inbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/fields?page_size=100")
    sku_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU}/fields?page_size=100")
    outbound_maps = option_maps(outbound_fields)
    inbound_maps = option_maps(inbound_fields)
    sku_maps = option_maps(sku_fields)
    add_lookup_option_maps(outbound_maps, outbound_fields)
    add_lookup_option_maps(inbound_maps, inbound_fields)
    add_lookup_option_maps(sku_maps, sku_fields)

    outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    inbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500")
    sku_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU}/records?page_size=500")

    inbound_sku_by_batch = {}
    for record in inbound:
        fields = record.get("fields") or {}
        sku_id = first_link_id(fields.get("标准SKU（数据清洗用）")) or first_link_id(fields.get("标准SKU"))
        if sku_id:
            inbound_sku_by_batch[record["record_id"]] = sku_id

    sku_by_key = defaultdict(list)
    sku_rows = {}
    for record in sku_records:
        fields = record.get("fields") or {}
        sku_id = canonical_sku_id(record, sku_maps)
        name = field_text(record, "货品名称", sku_maps)
        activity = field_text(record, "活动/快闪店名称", sku_maps)
        role = field_text(record, "角色", sku_maps)
        status = sku_status(record, sku_maps)
        if status in {"已合并停用", "停用", "已停用"} and sku_id == record["record_id"]:
            continue
        sku_rows[record["record_id"]] = {
            "sku_id": sku_id,
            "name": name,
            "activity": activity,
            "role": role,
            "status": status,
        }
        for key in [
            (norm(name), norm(activity), norm(role)),
            (norm(name), norm(activity), ""),
            (norm(name), "", norm(role)),
            (norm(name), "", ""),
        ]:
            if sku_id not in sku_by_key[key]:
                sku_by_key[key].append(sku_id)

    assignments = []
    skipped = []
    reason_counts = Counter()

    for record in outbound:
        fields = record.get("fields") or {}
        current = text_value(fields.get("出库标准SKU_ID"))
        if current:
            continue
        base = {
            "record_id": record["record_id"],
            "订单明细编号": text_value(fields.get("订单明细编号")),
            "订单编号": text_value(fields.get("订单编号")),
            "商品名称": text_value(fields.get("商品名称")),
            "活动/快闪店名称": field_text(record, "活动/快闪店名称", outbound_maps),
            "角色": field_text(record, "角色", outbound_maps),
        }

        batch_ids = link_ids(fields.get("出库批次"))
        batch_sku_ids = [inbound_sku_by_batch.get(batch_id) for batch_id in batch_ids if inbound_sku_by_batch.get(batch_id)]
        batch_sku_ids = list(dict.fromkeys(batch_sku_ids))
        if len(batch_sku_ids) == 1:
            assignments.append({**base, "推荐SKU_ID": batch_sku_ids[0], "来源": "出库批次反查标准SKU"})
            continue
        if len(batch_sku_ids) > 1:
            reason = "出库批次反查到多个SKU"
            skipped.append({**base, "原因": reason, "候选SKU_ID": " / ".join(batch_sku_ids)})
            reason_counts[reason] += 1
            continue

        name = base["商品名称"]
        activity = base["活动/快闪店名称"]
        role = base["角色"]
        candidates = []
        for key in [
            (norm(name), norm(activity), norm(role)),
            (norm(name), norm(activity), ""),
            (norm(name), "", norm(role)),
            (norm(name), "", ""),
        ]:
            candidates = sku_by_key.get(key) or []
            if candidates:
                break
        candidates = list(dict.fromkeys(candidates))
        if len(candidates) == 1:
            assignments.append({**base, "推荐SKU_ID": candidates[0], "来源": "库存台账名称/活动/角色匹配"})
        elif len(candidates) > 1:
            reason = "库存台账匹配到多个SKU"
            skipped.append({**base, "原因": reason, "候选SKU_ID": " / ".join(candidates[:10])})
            reason_counts[reason] += 1
        else:
            reason = "库存台账未匹配到SKU"
            skipped.append({**base, "原因": reason})
            reason_counts[reason] += 1

    out_dir = Path("data/feishu_backups/missing_outbound_batch_audit")
    assign_path = out_dir / "missing_outbound_standard_sku_id_assignments.csv"
    skipped_path = out_dir / "missing_outbound_standard_sku_id_skipped.csv"
    write_csv(assign_path, assignments)
    write_csv(skipped_path, skipped)

    if args.apply and assignments:
        updates = [
            {"record_id": row["record_id"], "fields": {"出库标准SKU_ID": row["推荐SKU_ID"]}}
            for row in assignments
        ]
        batch_update(updates)

    print(
        json.dumps(
            {
                "apply": args.apply,
                "assignments": len(assignments),
                "skipped": len(skipped),
                "skip_reasons": dict(reason_counts.most_common()),
                "assignments_csv": str(assign_path),
                "skipped_csv": str(skipped_path),
                "sample": assignments[:20],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
