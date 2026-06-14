import csv
import json
import sys
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND = "tblVxO6jdNT9Q25Z"
OUTBOUND = "tblYdrsbDiXLrkhy"
ORDER = "tblLu9VwlHhUGuMq"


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


def update_or_create_formula(table_id, fields, field_name, expression, formatter="", data_type="number"):
    prop = {"formula_expression": expression, "formatter": formatter}
    if data_type == "number":
        prop["type"] = {"data_type": 2, "ui_type": "Number", "ui_property": {"formatter": formatter or "0.00"}}
    field = field_by_name(fields, field_name)
    if field:
        try:
            request_json(
                "PUT",
                f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields/{field['field_id']}",
                body={"field_name": field_name, "type": 20, "property": prop},
            )
            print(f"已更新公式字段：{field_name}")
            return field
        except Exception as exc:
            v2_name = f"{field_name} v2"
            print(f"更新公式失败，创建 {v2_name}: {exc}")
            return ensure_field(table_id, fields, v2_name, 20, prop)
    return ensure_field(table_id, fields, field_name, 20, prop)


def link_ids(value):
    ids = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                ids.extend(item.get("record_ids") or [])
    elif isinstance(value, dict):
        ids.extend(value.get("record_ids") or [])
    return ids


def num(value):
    if value is None or value == "":
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, list) and value:
        return num(value[0])
    if isinstance(value, dict):
        for key in ("value", "text", "number"):
            if key in value:
                return num(value[key])
    try:
        return float(str(value).replace(",", "").replace("¥", "").replace("￥", "").strip())
    except ValueError:
        return 0.0


def text_value(value):
    if value is None:
        return ""
    if isinstance(value, list):
        return " ".join(text_value(v) for v in value)
    if isinstance(value, dict):
        for key in ("text", "name", "value", "number"):
            if key in value:
                return text_value(value[key])
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def batch_update(table_id, updates, label, chunk_size=500):
    for start in range(0, len(updates), chunk_size):
        chunk = updates[start : start + chunk_size]
        request_json("POST", f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/records/batch_update", body={"records": chunk})
        print(f"{label} {min(start + chunk_size, len(updates))}/{len(updates)}")


def main():
    inbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/fields?page_size=100")
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    order_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/fields?page_size=100")

    # Ensure/repair outbound formula fields.
    out_qty = fid(outbound_fields, "出库数量")
    batch = fid(outbound_fields, "出库批次")
    batch_remaining = fid(outbound_fields, "批次剩余数量")
    batch_cost = fid(outbound_fields, "批次实际单件成本")
    old_cost = fid(outbound_fields, "出库总价")
    batch_sku = fid(outbound_fields, "批次标准SKU")
    old_sku = fid(outbound_fields, "货品编号")

    ensure_field(
        OUTBOUND,
        outbound_fields,
        "成本核算口径",
        3,
        {"options": [{"name": n} for n in ["批次成本", "旧成本", "待补批次", "无需追溯"]]},
    )
    cost_basis = fid(outbound_fields, "成本核算口径")

    update_or_create_formula(
        OUTBOUND,
        outbound_fields,
        "批次可用数量（含本行）",
        f"bitable::$table[{OUTBOUND}].$field[{batch_remaining}]+bitable::$table[{OUTBOUND}].$field[{out_qty}]",
        "0",
    )
    update_or_create_formula(
        OUTBOUND,
        outbound_fields,
        "批次异常提示",
        f"IF(ISBLANK(bitable::$table[{OUTBOUND}].$field[{batch}]),\"未选择出库批次\",IF(bitable::$table[{OUTBOUND}].$field[{old_sku}]!=bitable::$table[{OUTBOUND}].$field[{batch_sku}],\"SKU与出库批次不一致\",IF(bitable::$table[{OUTBOUND}].$field[{batch_remaining}]<0,\"该批次已被超额出库\",\"正常\")))",
        "",
        data_type="text",
    )
    update_or_create_formula(
        OUTBOUND,
        outbound_fields,
        "最终出库成本",
        f"IF(NOT(ISBLANK(bitable::$table[{OUTBOUND}].$field[{batch}])),bitable::$table[{OUTBOUND}].$field[{out_qty}]*bitable::$table[{OUTBOUND}].$field[{batch_cost}],IF(OR(bitable::$table[{OUTBOUND}].$field[{cost_basis}]=\"旧成本\",bitable::$table[{OUTBOUND}].$field[{cost_basis}]=\"无需追溯\"),bitable::$table[{OUTBOUND}].$field[{old_cost}],BLANK()))",
        "0.00",
    )

    # Ensure order status still exists.
    ensure_field(
        ORDER,
        order_fields,
        "成本状态",
        3,
        {"options": [{"name": "正常"}, {"name": "成本批次未完整关联"}]},
    )

    # Mark cost basis conservatively.
    out_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    updates = []
    for rec in out_records:
        fields = rec.get("fields") or {}
        has_batch = bool(link_ids(fields.get("出库批次")))
        current = text_value(fields.get("成本核算口径"))
        if current:
            continue
        status = text_value(fields.get("订单状态"))
        value = "批次成本" if has_batch else ("无需追溯" if "完成" in status or "已完成" in status else "待补批次")
        updates.append({"record_id": rec["record_id"], "fields": {"成本核算口径": value}})
    if updates:
        batch_update(OUTBOUND, updates, "已更新成本核算口径")

    print(json.dumps({"cost_basis_updates": len(updates)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
