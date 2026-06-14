import json
import sys
import time
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
SKU_TABLE_ID = "tblEuHjWUyEMAlmP"
INBOUND_TABLE_ID = "tblVxO6jdNT9Q25Z"
OUT_DIR = Path("data/feishu_backups/sku_inventory_value_actual_cost_fix")


def field_by_name(fields, name):
    return next((field for field in fields if field.get("field_name") == name), None)


def require_field(fields, name):
    field = field_by_name(fields, name)
    if not field:
        names = ", ".join(field.get("field_name", "") for field in fields)
        raise RuntimeError(f"Missing field: {name}; available: {names}")
    return field


def number_formula_property(expression, formatter="0.00"):
    return {
        "formula_expression": expression,
        "formatter": formatter,
        "type": {
            "data_type": 2,
            "ui_type": "Number",
            "ui_property": {"formatter": formatter},
        },
    }


def create_or_update_formula(table_id, fields, field_name, expression, formatter="0.00"):
    existing = field_by_name(fields, field_name)
    body = {
        "field_name": field_name,
        "type": 20,
        "property": number_formula_property(expression, formatter),
    }
    if existing:
        request_json(
            "PUT",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields/{existing['field_id']}",
            body=body,
        )
        return existing["field_id"]
    data = request_json("POST", f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields", body=body)
    field = data.get("field") or data
    fields.append(field)
    return field["field_id"]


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

    inbound_sellable = require_field(inbound_fields, "【算】可售剩余数量")
    inbound_cost = require_field(inbound_fields, "实际单件成本")
    inbound_standard_sku = require_field(inbound_fields, "标准SKU（数据清洗用）")

    sku_primary = require_field(sku_fields, "货品编号(引）")
    sku_remaining = require_field(sku_fields, "剩余库存")
    sku_official_price = require_field(sku_fields, "官方售价（元）")
    sku_inventory_value = require_field(sku_fields, "库存总价值")

    batch_value_expr = (
        f"bitable::$table[{INBOUND_TABLE_ID}].$field[{inbound_sellable['field_id']}]"
        f"*bitable::$table[{INBOUND_TABLE_ID}].$field[{inbound_cost['field_id']}]"
    )
    batch_value_field_id = create_or_update_formula(
        INBOUND_TABLE_ID,
        inbound_fields,
        "【算】可售库存成本",
        batch_value_expr,
        "0.00",
    )

    inventory_value_expr = (
        f"IF("
        f"bitable::$table[{SKU_TABLE_ID}].$field[{sku_remaining['field_id']}]<0,"
        f"bitable::$table[{SKU_TABLE_ID}].$field[{sku_remaining['field_id']}]"
        f"*bitable::$table[{SKU_TABLE_ID}].$field[{sku_official_price['field_id']}],"
        f"bitable::$table[{INBOUND_TABLE_ID}]"
        f".FILTER(CurrentValue.$column[{inbound_standard_sku['field_id']}].CONTAIN("
        f"bitable::$table[{SKU_TABLE_ID}].$field[{sku_primary['field_id']}]))"
        f".$column[{batch_value_field_id}].LISTCOMBINE().SUM()"
        f")"
    )

    request_json(
        "PUT",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE_ID}/fields/{sku_inventory_value['field_id']}",
        body={
            "field_name": sku_inventory_value["field_name"],
            "type": 20,
            "property": number_formula_property(inventory_value_expr, "0.00"),
        },
    )

    time.sleep(20)
    sku_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE_ID}/records?page_size=500")
    total_inventory_value = 0.0
    positive_inventory_value = 0.0
    shortage_value = 0.0
    for record in sku_records:
        value = number_value((record.get("fields") or {}).get("库存总价值"))
        total_inventory_value += value
        if value >= 0:
            positive_inventory_value += value
        else:
            shortage_value += value

    result = {
        "field_backup": str(backup_path),
        "created_or_updated_inbound_field": {
            "field_name": "【算】可售库存成本",
            "field_id": batch_value_field_id,
        },
        "updated_sku_field": {
            "field_name": sku_inventory_value["field_name"],
            "field_id": sku_inventory_value["field_id"],
        },
        "formulas": {
            "batch_value": batch_value_expr,
            "inventory_value": inventory_value_expr,
        },
        "after_update": {
            "库存总价值合计": round(total_inventory_value, 2),
            "正库存价值合计": round(positive_inventory_value, 2),
            "缺货/预售价值合计": round(shortage_value, 2),
        },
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
