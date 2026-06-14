import json
import sys
import time
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
SKU_TABLE_ID = "tblEuHjWUyEMAlmP"
INBOUND_TABLE_ID = "tblVxO6jdNT9Q25Z"
OUT_DIR = Path("data/feishu_backups/sku_stock_metrics_standard_inbound_fix")


def field_by_name(fields, name):
    return next((field for field in fields if field.get("field_name") == name), None)


def require_field(fields, name):
    field = field_by_name(fields, name)
    if not field:
        names = ", ".join(field.get("field_name", "") for field in fields)
        raise RuntimeError(f"Missing field: {name}; available: {names}")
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


def create_or_update_formula(table_id, fields, name, expression, formatter="0"):
    existing = field_by_name(fields, name)
    body = {"field_name": name, "type": 20, "property": formula_property(expression, formatter)}
    if existing:
        request_json("PUT", f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields/{existing['field_id']}", body=body)
        return existing
    data = request_json("POST", f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields", body=body)
    field = data.get("field") or data
    fields.append(field)
    return field


def update_formula(table_id, field, expression, formatter="0"):
    request_json(
        "PUT",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields/{field['field_id']}",
        body={
            "field_name": field["field_name"],
            "type": 20,
            "property": formula_property(expression, formatter),
        },
    )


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


def link_ids(value):
    if isinstance(value, dict):
        return value.get("record_ids") or []
    if isinstance(value, list):
        ids = []
        for item in value:
            ids.extend(link_ids(item))
        return ids
    return []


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

    sku_primary = require_field(sku_fields, "货品编号(引）")
    sku_demand = require_field(sku_fields, "需求占用数量")
    sku_remaining = require_field(sku_fields, "剩余库存")
    sku_official_price = require_field(sku_fields, "官方售价（元）")
    sku_inventory_value = require_field(sku_fields, "库存总价值")
    sku_inbound_value = require_field(sku_fields, "库存进货总价")

    inbound_standard_sku = require_field(inbound_fields, "标准SKU（数据清洗用）")
    inbound_qty = require_field(inbound_fields, "入库数量")
    inbound_sellable_cost = require_field(inbound_fields, "【算】可售库存成本")

    standard_inbound_expr = (
        f"bitable::$table[{INBOUND_TABLE_ID}]"
        f".FILTER(CurrentValue.$column[{inbound_standard_sku['field_id']}].CONTAIN("
        f"bitable::$table[{SKU_TABLE_ID}].$field[{sku_primary['field_id']}]))"
        f".$column[{inbound_qty['field_id']}].LISTCOMBINE().SUM()"
    )
    standard_inbound = create_or_update_formula(
        SKU_TABLE_ID,
        sku_fields,
        "【算】累积入库数量（标准SKU）",
        standard_inbound_expr,
        "0",
    )

    remaining_expr = (
        f"bitable::$table[{SKU_TABLE_ID}].$field[{standard_inbound['field_id']}]"
        f"-bitable::$table[{SKU_TABLE_ID}].$field[{sku_demand['field_id']}]"
    )
    update_formula(SKU_TABLE_ID, sku_remaining, remaining_expr, "0")

    inbound_value_expr = (
        f"bitable::$table[{SKU_TABLE_ID}].$field[{standard_inbound['field_id']}]"
        f"*bitable::$table[{SKU_TABLE_ID}].$field[{sku_official_price['field_id']}]"
    )
    update_formula(SKU_TABLE_ID, sku_inbound_value, inbound_value_expr, "0.00")

    inventory_value_expr = (
        f"IF("
        f"bitable::$table[{SKU_TABLE_ID}].$field[{sku_remaining['field_id']}]<0,"
        f"bitable::$table[{SKU_TABLE_ID}].$field[{sku_remaining['field_id']}]"
        f"*bitable::$table[{SKU_TABLE_ID}].$field[{sku_official_price['field_id']}],"
        f"bitable::$table[{INBOUND_TABLE_ID}]"
        f".FILTER(CurrentValue.$column[{inbound_standard_sku['field_id']}].CONTAIN("
        f"bitable::$table[{SKU_TABLE_ID}].$field[{sku_primary['field_id']}]))"
        f".$column[{inbound_sellable_cost['field_id']}].LISTCOMBINE().SUM()"
        f")"
    )
    update_formula(SKU_TABLE_ID, sku_inventory_value, inventory_value_expr, "0.00")

    time.sleep(30)

    sku_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE_ID}/records?page_size=500")
    inbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND_TABLE_ID}/records?page_size=500")
    expected = {record["record_id"]: 0.0 for record in sku_records}
    for record in inbound_records:
        fields = record.get("fields") or {}
        qty = number_value(fields.get("入库数量"))
        for sku_id in link_ids(fields.get("标准SKU（数据清洗用）")):
            expected[sku_id] = expected.get(sku_id, 0.0) + qty

    mismatch_count = 0
    totals = {
        "标准SKU累积入库数量": 0.0,
        "需求占用数量": 0.0,
        "剩余库存": 0.0,
        "库存总价值": 0.0,
        "正库存总价": 0.0,
        "缺货/预售总价": 0.0,
        "库存进货总价": 0.0,
    }
    mismatch_sample = []
    for record in sku_records:
        fields = record.get("fields") or {}
        standard_qty = number_value(fields.get("【算】累积入库数量（标准SKU）"))
        exp = expected.get(record["record_id"], 0.0)
        if abs(standard_qty - exp) > 0.000001:
            mismatch_count += 1
            if len(mismatch_sample) < 20:
                mismatch_sample.append(
                    {
                        "record_id": record["record_id"],
                        "货品名称": str(fields.get("货品名称", "")),
                        "标准SKU累积入库数量": standard_qty,
                        "按入库表汇总": exp,
                    }
                )
        demand = number_value(fields.get("需求占用数量"))
        remaining = number_value(fields.get("剩余库存"))
        inventory_value = number_value(fields.get("库存总价值"))
        inbound_value = number_value(fields.get("库存进货总价"))
        totals["标准SKU累积入库数量"] += standard_qty
        totals["需求占用数量"] += demand
        totals["剩余库存"] += remaining
        totals["库存总价值"] += inventory_value
        totals["库存进货总价"] += inbound_value
        if inventory_value >= 0:
            totals["正库存总价"] += inventory_value
        else:
            totals["缺货/预售总价"] += inventory_value

    result = {
        "field_backup": str(backup_path),
        "standard_inbound_field": {
            "field_name": standard_inbound["field_name"],
            "field_id": standard_inbound["field_id"],
        },
        "updated_fields": [
            {"field_name": sku_remaining["field_name"], "field_id": sku_remaining["field_id"]},
            {"field_name": sku_inbound_value["field_name"], "field_id": sku_inbound_value["field_id"]},
            {"field_name": sku_inventory_value["field_name"], "field_id": sku_inventory_value["field_id"]},
        ],
        "mismatch_count_after_wait": mismatch_count,
        "mismatch_sample": mismatch_sample,
        "totals_after_update": {k: round(v, 2) for k, v in totals.items()},
        "formulas": {
            "standard_inbound": standard_inbound_expr,
            "remaining": remaining_expr,
            "inbound_value": inbound_value_expr,
            "inventory_value": inventory_value_expr,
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
