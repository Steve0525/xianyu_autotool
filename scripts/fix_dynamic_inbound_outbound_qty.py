import argparse
import json
import sys
from collections import defaultdict

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND = "tblVxO6jdNT9Q25Z"
OUTBOUND = "tblYdrsbDiXLrkhy"


def field_by_name(fields, name):
    return next((field for field in fields if field.get("field_name") == name), None)


def require_field(fields, name):
    field = field_by_name(fields, name)
    if not field:
        raise RuntimeError(f"Missing field: {name}")
    return field


def formula_property(expression, formatter="0", data_type=2):
    return {
        "formula_expression": expression,
        "formatter": formatter,
        "type": {
            "data_type": data_type,
            "ui_type": "Number" if data_type == 2 else "Text",
            "ui_property": {"formatter": formatter},
        },
    }


def field_payload(field_name, field_type, property_=None):
    body = {"field_name": field_name, "type": field_type}
    if property_ is not None:
        body["property"] = property_
    return body


def create_field(table_id, fields, field_name, field_type, property_, apply):
    existing = field_by_name(fields, field_name)
    if existing:
        return existing
    body = field_payload(field_name, field_type, property_)
    if not apply:
        print(f"DRY-RUN create field: {field_name}")
        return {"field_name": field_name, "field_id": f"DRY_{field_name}", "type": field_type, "property": property_}
    data = request_json("POST", f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields", body=body)
    field = data.get("field") or data
    fields.append(field)
    print(f"Created field: {field_name}")
    return field


def update_field(table_id, field, field_name, field_type, property_, apply):
    current_name = field.get("field_name")
    current_property = field.get("property")
    if current_name == field_name and current_property == property_ and field.get("type") == field_type:
        return
    body = field_payload(field_name, field_type, property_)
    if not apply:
        print(f"DRY-RUN update field: {current_name} -> {field_name}")
        return
    request_json(
        "PUT",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields/{field['field_id']}",
        body=body,
    )
    print(f"Updated field: {current_name} -> {field_name}")


def number_value(value):
    if value in (None, ""):
        return 0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, list):
        return sum(number_value(item) for item in value)
    if isinstance(value, dict):
        for key in ("value", "number", "text"):
            if key in value:
                return number_value(value[key])
    try:
        return float(str(value).replace(",", "").strip())
    except ValueError:
        return 0


def linked_record_ids(value):
    ids = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                ids.extend(item.get("record_ids") or [])
    elif isinstance(value, dict):
        ids.extend(value.get("record_ids") or [])
    return ids


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="Write field changes to Feishu.")
    parser.add_argument("--validate", action="store_true", help="Fetch records after changes and compare counts.")
    args = parser.parse_args()

    inbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/fields?page_size=100")
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")

    in_id = require_field(inbound_fields, "入库ID")
    in_qty = require_field(inbound_fields, "入库数量")
    old_out_qty = field_by_name(inbound_fields, "已出库数量") or require_field(inbound_fields, "【旧】已出库数量（静态）")
    remaining = require_field(inbound_fields, "剩余数量")
    out_batch = require_field(outbound_fields, "出库批次")
    out_qty = require_field(outbound_fields, "出库数量")
    out_batch_remaining = require_field(outbound_fields, "批次剩余数量")

    if old_out_qty["field_name"] == "已出库数量":
        update_field(INBOUND, old_out_qty, "【旧】已出库数量（静态）", old_out_qty["type"], old_out_qty.get("property"), args.apply)
        old_out_qty["field_name"] = "【旧】已出库数量（静态）"

    dynamic_out_expression = (
        f"bitable::$table[{OUTBOUND}]"
        f".FILTER(CurrentValue.$column[{out_batch['field_id']}].CONTAIN("
        f"bitable::$table[{INBOUND}].$field[{in_id['field_id']}]))"
        f".$column[{out_qty['field_id']}].LISTCOMBINE().SUM()"
    )
    dynamic_out_property = formula_property(dynamic_out_expression, "0")
    dynamic_out = create_field(INBOUND, inbound_fields, "【算】已出库数量", 20, dynamic_out_property, args.apply)

    remaining_property = formula_property(
        f"bitable::$table[{INBOUND}].$field[{in_qty['field_id']}]-"
        f"bitable::$table[{INBOUND}].$field[{dynamic_out['field_id']}]",
        "0",
    )
    update_field(INBOUND, remaining, "剩余数量", 20, remaining_property, args.apply)

    batch_remaining_property = formula_property(
        f"bitable::$table[{OUTBOUND}].$field[{out_batch['field_id']}]."
        f"$column[{remaining['field_id']}]",
        "0",
    )
    update_field(OUTBOUND, out_batch_remaining, "批次剩余数量", 20, batch_remaining_property, args.apply)

    if not args.validate:
        print(json.dumps({"apply": args.apply, "validation": "skipped"}, ensure_ascii=False, indent=2))
        return

    inbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500")
    outbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")

    expected = defaultdict(float)
    for rec in outbound_records:
        fields = rec.get("fields") or {}
        qty = number_value(fields.get("出库数量"))
        for batch_id in linked_record_ids(fields.get("出库批次")):
            expected[batch_id] += qty

    mismatches = []
    negative_remaining = []
    for rec in inbound_records:
        fields = rec.get("fields") or {}
        record_id = rec["record_id"]
        dynamic_value = number_value(fields.get("【算】已出库数量"))
        expected_value = expected.get(record_id, 0)
        if abs(dynamic_value - expected_value) > 0.0001:
            mismatches.append(
                {
                    "record_id": record_id,
                    "入库ID": fields.get("入库ID"),
                    "动态已出库": dynamic_value,
                    "按出库明细计算": expected_value,
                }
            )
        if number_value(fields.get("剩余数量")) < 0:
            negative_remaining.append(
                {
                    "record_id": record_id,
                    "入库ID": fields.get("入库ID"),
                    "剩余数量": number_value(fields.get("剩余数量")),
                }
            )

    print(
        json.dumps(
            {
                "apply": args.apply,
                "inbound_records": len(inbound_records),
                "outbound_records": len(outbound_records),
                "dynamic_mismatch_count": len(mismatches),
                "dynamic_mismatch_sample": mismatches[:20],
                "negative_remaining_count": len(negative_remaining),
                "negative_remaining_sample": negative_remaining[:20],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
