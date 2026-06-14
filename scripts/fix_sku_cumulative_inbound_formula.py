import json
import sys
import time
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
SKU_TABLE_ID = "tblEuHjWUyEMAlmP"
INBOUND_TABLE_ID = "tblVxO6jdNT9Q25Z"
OUT_DIR = Path("data/feishu_backups/sku_cumulative_inbound_formula_fix")


def field_by_name(fields, name):
    return next((field for field in fields if field.get("field_name") == name), None)


def require_field(fields, name):
    field = field_by_name(fields, name)
    if not field:
        names = ", ".join(field.get("field_name", "") for field in fields)
        raise RuntimeError(f"Missing field: {name}; available: {names}")
    return field


def formula_property(expression, formatter="0"):
    return {
        "formula_expression": expression,
        "formatter": formatter,
        "type": {
            "data_type": 2,
            "ui_type": "Number",
            "ui_property": {"formatter": formatter},
        },
    }


def number_value(value):
    if value in (None, ""):
        return 0.0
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
        return 0.0


def text_value(value):
    if value is None:
        return ""
    if isinstance(value, list):
        return " ".join(text_value(item) for item in value).strip()
    if isinstance(value, dict):
        for key in ("text", "name", "value", "number"):
            if key in value:
                return text_value(value[key])
        if "record_ids" in value:
            return " ".join(value.get("record_ids") or [])
        return json.dumps(value, ensure_ascii=False)
    return str(value).strip()


def link_ids(value):
    if isinstance(value, dict):
        return value.get("record_ids") or []
    if isinstance(value, list):
        ids = []
        for item in value:
            ids.extend(link_ids(item))
        return ids
    return []


def first_existing(fields, names):
    for name in names:
        if name in fields:
            return fields.get(name)
    return None


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    sku_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE_ID}/fields?page_size=100")
    inbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND_TABLE_ID}/fields?page_size=100")

    backup_path = OUT_DIR / f"field_backup_before_fix_{stamp}.json"
    backup_path.write_text(
        json.dumps({"sku_fields": sku_fields, "inbound_fields": inbound_fields}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    cumulative_inbound = require_field(sku_fields, "累积入库数量")
    sku_primary = require_field(sku_fields, "货品编号(引）")
    inbound_standard_sku = require_field(inbound_fields, "标准SKU（数据清洗用）")
    inbound_qty = require_field(inbound_fields, "入库数量")

    expression = (
        f"bitable::$table[{INBOUND_TABLE_ID}]"
        f".FILTER(CurrentValue.$column[{inbound_standard_sku['field_id']}].CONTAIN("
        f"bitable::$table[{SKU_TABLE_ID}].$field[{sku_primary['field_id']}]))"
        f".$column[{inbound_qty['field_id']}].LISTCOMBINE().SUM()"
    )

    request_json(
        "PUT",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE_ID}/fields/{cumulative_inbound['field_id']}",
        body={
            "field_name": cumulative_inbound["field_name"],
            "type": 20,
            "property": formula_property(expression, "0"),
        },
    )

    time.sleep(15)

    sku_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE_ID}/records?page_size=500")
    inbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND_TABLE_ID}/records?page_size=500")

    expected_by_sku = {}
    for record in sku_records:
        expected_by_sku[record["record_id"]] = 0.0
    for record in inbound_records:
        fields = record.get("fields") or {}
        qty = number_value(fields.get("入库数量"))
        for sku_id in link_ids(fields.get("标准SKU（数据清洗用）")):
            expected_by_sku[sku_id] = expected_by_sku.get(sku_id, 0.0) + qty

    mismatches = []
    for record in sku_records:
        fields = record.get("fields") or {}
        actual = number_value(fields.get("累积入库数量"))
        expected = expected_by_sku.get(record["record_id"], 0.0)
        if abs(actual - expected) > 0.000001:
            mismatches.append(
                {
                    "record_id": record["record_id"],
                    "货品编号": text_value(fields.get("货品编号(引）")),
                    "货品名称": text_value(fields.get("货品名称")),
                    "公式累积入库数量": actual,
                    "按标准SKU关联汇总": expected,
                    "差异": actual - expected,
                }
            )

    result = {
        "field_backup": str(backup_path),
        "updated_field": {
            "field_name": cumulative_inbound["field_name"],
            "field_id": cumulative_inbound["field_id"],
            "old_type": cumulative_inbound.get("type"),
            "new_type": 20,
        },
        "formula_expression": expression,
        "sku_records": len(sku_records),
        "inbound_records": len(inbound_records),
        "mismatch_count_after_wait": len(mismatches),
        "mismatch_sample": mismatches[:30],
    }
    result_path = OUT_DIR / f"result_{stamp}.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
