import json
import sys
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
SKU_TABLE_ID = "tblEuHjWUyEMAlmP"
INBOUND_TABLE_ID = "tblVxO6jdNT9Q25Z"
OUT_DIR = Path("data/feishu_backups/inventory_price_audit")


def field_by_name(fields, name):
    return next((field for field in fields if field.get("field_name") == name), None)


def require_field(fields, name):
    field = field_by_name(fields, name)
    if not field:
        names = ", ".join(field.get("field_name", "") for field in fields)
        raise RuntimeError(f"Missing field: {name}; available: {names}")
    return field


def formula_property(expression, formatter="0.00"):
    return {
        "formula_expression": expression,
        "formatter": formatter,
        "type": {
            "data_type": 2,
            "ui_type": "Number",
            "ui_property": {"formatter": formatter},
        },
    }


def update_formula(table_id, field, expression, formatter="0.00"):
    request_json(
        "PUT",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields/{field['field_id']}",
        body={
            "field_name": field["field_name"],
            "type": 20,
            "property": formula_property(expression, formatter),
        },
    )


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    sku_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE_ID}/fields?page_size=100")
    inbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND_TABLE_ID}/fields?page_size=100")

    sku_name = require_field(sku_fields, "货品名称")
    sku_remaining = require_field(sku_fields, "剩余库存")
    sku_official_price = require_field(sku_fields, "官方售价（元）")
    sku_inventory_value = require_field(sku_fields, "库存总价值")
    sku_inbound_value = require_field(sku_fields, "库存进货总价")
    sku_outbound_value = require_field(sku_fields, "库存出库总价值")

    inbound_standard_name = require_field(inbound_fields, "标准商品名称")
    inbound_total_cost = require_field(inbound_fields, "进货总价")
    inbound_sellable_cost = require_field(inbound_fields, "【算】可售库存成本")

    backup = {
        "sku_inventory_value": sku_inventory_value,
        "sku_inbound_value": sku_inbound_value,
        "sku_outbound_value": sku_outbound_value,
    }
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    backup_path = OUT_DIR / f"cost_formula_backup_{stamp}.json"
    backup_path.write_text(json.dumps(backup, ensure_ascii=False, indent=2), encoding="utf-8")

    # Total purchase cost should come from inbound batch static actual costs,
    # not official/shop price.
    inbound_value_expr = (
        f"bitable::$table[{INBOUND_TABLE_ID}]"
        f".FILTER(CurrentValue.$column[{inbound_standard_name['field_id']}]"
        f"=bitable::$table[{SKU_TABLE_ID}].$field[{sku_name['field_id']}])"
        f".$column[{inbound_total_cost['field_id']}].LISTCOMBINE().SUM()"
    )

    # Current inventory value: positive stock uses remaining batch actual cost;
    # shortage/preorder remains estimated by official shop price because no batch exists yet.
    inventory_value_expr = (
        f"IF("
        f"bitable::$table[{SKU_TABLE_ID}].$field[{sku_remaining['field_id']}]<0,"
        f"bitable::$table[{SKU_TABLE_ID}].$field[{sku_remaining['field_id']}]"
        f"*bitable::$table[{SKU_TABLE_ID}].$field[{sku_official_price['field_id']}],"
        f"bitable::$table[{INBOUND_TABLE_ID}]"
        f".FILTER(CurrentValue.$column[{inbound_standard_name['field_id']}]"
        f"=bitable::$table[{SKU_TABLE_ID}].$field[{sku_name['field_id']}])"
        f".$column[{inbound_sellable_cost['field_id']}].LISTCOMBINE().SUM()"
        f")"
    )

    # Keep this as a price/value metric for sold/occupied demand, because there
    # is no reliable SKU-level actual cost aggregation without double-counting
    # split batches. Cost/profit is handled in outbound/order tables.
    outbound_value_expr = (
        f"bitable::$table[{SKU_TABLE_ID}].$field[fld4sHJtxN]"
        f"*bitable::$table[{SKU_TABLE_ID}].$field[{sku_official_price['field_id']}]"
    )

    update_formula(SKU_TABLE_ID, sku_inbound_value, inbound_value_expr, "0.00")
    update_formula(SKU_TABLE_ID, sku_inventory_value, inventory_value_expr, "0.00")
    update_formula(SKU_TABLE_ID, sku_outbound_value, outbound_value_expr, "0.00")

    result = {
        "backup": str(backup_path),
        "updated": [
            {"field_name": sku_inbound_value["field_name"], "field_id": sku_inbound_value["field_id"], "formula": inbound_value_expr},
            {"field_name": sku_inventory_value["field_name"], "field_id": sku_inventory_value["field_id"], "formula": inventory_value_expr},
            {"field_name": sku_outbound_value["field_name"], "field_id": sku_outbound_value["field_id"], "formula": outbound_value_expr},
        ],
    }
    result_path = OUT_DIR / f"cost_formula_result_{stamp}.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
