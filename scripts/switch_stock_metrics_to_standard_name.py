import json
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
SKU_TABLE_ID = "tblEuHjWUyEMAlmP"
INBOUND_TABLE_ID = "tblVxO6jdNT9Q25Z"
OUTBOUND_TABLE_ID = "tblYdrsbDiXLrkhy"
OUT_DIR = Path("data/feishu_backups/standard_name_stock_metrics")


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


def batch_update(table_id, updates, chunk_size=500):
    for start in range(0, len(updates), chunk_size):
        chunk = updates[start : start + chunk_size]
        request_json(
            "POST",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/records/batch_update",
            body={"records": chunk},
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


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    sku_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE_ID}/fields?page_size=100")
    inbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND_TABLE_ID}/fields?page_size=100")
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND_TABLE_ID}/fields?page_size=100")
    sku_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE_ID}/records?page_size=500")
    inbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND_TABLE_ID}/records?page_size=500")

    backup_path = OUT_DIR / f"backup_before_standard_name_metrics_{stamp}.json"
    backup_path.write_text(
        json.dumps(
            {
                "sku_fields": sku_fields,
                "inbound_fields": inbound_fields,
                "outbound_fields": outbound_fields,
                "sku_records": sku_records,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    sku_name = require_field(sku_fields, "货品名称")
    sku_demand = require_field(sku_fields, "需求占用数量")
    sku_remaining = require_field(sku_fields, "剩余库存")
    sku_official_price = require_field(sku_fields, "官方售价（元）")
    sku_inventory_value = require_field(sku_fields, "库存总价值")
    sku_inbound_value = require_field(sku_fields, "库存进货总价")

    inbound_standard_name = require_field(inbound_fields, "标准商品名称")
    inbound_standard_sku = field_by_name(inbound_fields, "标准SKU（数据清洗用）")
    inbound_qty = require_field(inbound_fields, "入库数量")
    inbound_sellable_cost = require_field(inbound_fields, "【算】可售库存成本")

    outbound_name = require_field(outbound_fields, "商品名称")
    outbound_qty = require_field(outbound_fields, "出库数量")
    outbound_status = require_field(outbound_fields, "【填】库存处理状态")

    # One-time alignment: make SKU primary name follow the canonical standard
    # product name already stored on inbound rows, so future formulas can use
    # names instead of the migration-only standard SKU link.
    standard_names_by_sku = defaultdict(Counter)
    if inbound_standard_sku:
        for record in inbound_records:
            fields = record.get("fields") or {}
            standard_name = text_value(fields.get("标准商品名称"))
            if not standard_name:
                continue
            for sku_id in link_ids(fields.get("标准SKU（数据清洗用）")):
                standard_names_by_sku[sku_id][standard_name] += 1

    sku_name_updates = []
    sku_name_conflicts = []
    sku_by_id = {record["record_id"]: record for record in sku_records}
    for sku_id, counter in standard_names_by_sku.items():
        if not counter or sku_id not in sku_by_id:
            continue
        most_common = counter.most_common()
        recommended = most_common[0][0]
        if len(most_common) > 1:
            sku_name_conflicts.append(
                {
                    "sku_record_id": sku_id,
                    "current_name": text_value((sku_by_id[sku_id].get("fields") or {}).get("货品名称")),
                    "name_candidates": [{"name": name, "count": count} for name, count in most_common],
                }
            )
            continue
        current_raw = (sku_by_id[sku_id].get("fields") or {}).get("货品名称")
        current = "" if current_raw is None else str(current_raw)
        current_display = text_value(current_raw)
        if current != recommended:
            sku_name_updates.append(
                {
                    "record_id": sku_id,
                    "fields": {"货品名称": recommended},
                    "_before": current,
                    "_before_display": current_display,
                    "_after": recommended,
                }
            )

    update_payloads = [{"record_id": row["record_id"], "fields": row["fields"]} for row in sku_name_updates]
    if update_payloads:
        batch_update(SKU_TABLE_ID, update_payloads)

    excluded_statuses = ["已取消不扣库", "已退款取消", "已退回入库", "无需扣库"]
    excluded_expr = ",".join(
        f'CurrentValue.$column[{outbound_status["field_id"]}]="{status}"' for status in excluded_statuses
    )
    demand_expr = (
        f"bitable::$table[{OUTBOUND_TABLE_ID}]"
        f".FILTER(CurrentValue.$column[{outbound_name['field_id']}]"
        f"=bitable::$table[{SKU_TABLE_ID}].$field[{sku_name['field_id']}]"
        f"&&NOT(OR({excluded_expr})))"
        f".$column[{outbound_qty['field_id']}].LISTCOMBINE().SUM()"
    )
    update_formula(SKU_TABLE_ID, sku_demand, demand_expr, "0")

    standard_inbound_expr = (
        f"bitable::$table[{INBOUND_TABLE_ID}]"
        f".FILTER(CurrentValue.$column[{inbound_standard_name['field_id']}]"
        f"=bitable::$table[{SKU_TABLE_ID}].$field[{sku_name['field_id']}])"
        f".$column[{inbound_qty['field_id']}].LISTCOMBINE().SUM()"
    )
    standard_inbound = create_or_update_formula(
        SKU_TABLE_ID,
        sku_fields,
        "【算】累积入库数量（标准商品名称）",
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
        f".FILTER(CurrentValue.$column[{inbound_standard_name['field_id']}]"
        f"=bitable::$table[{SKU_TABLE_ID}].$field[{sku_name['field_id']}])"
        f".$column[{inbound_sellable_cost['field_id']}].LISTCOMBINE().SUM()"
        f")"
    )
    update_formula(SKU_TABLE_ID, sku_inventory_value, inventory_value_expr, "0.00")

    time.sleep(30)
    sku_records_after = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE_ID}/records?page_size=500")

    expected_by_name = defaultdict(float)
    for record in inbound_records:
        fields = record.get("fields") or {}
        name = text_value(fields.get("标准商品名称"))
        if name:
            expected_by_name[name] += number_value(fields.get("入库数量"))

    totals = defaultdict(float)
    mismatch_sample = []
    for record in sku_records_after:
        fields = record.get("fields") or {}
        name = text_value(fields.get("货品名称"))
        standard_qty = number_value(fields.get("【算】累积入库数量（标准商品名称）"))
        expected = expected_by_name.get(name, 0.0)
        if abs(standard_qty - expected) > 0.000001 and len(mismatch_sample) < 30:
            mismatch_sample.append(
                {
                    "record_id": record["record_id"],
                    "货品名称": name,
                    "公式数量": standard_qty,
                    "按入库标准商品名称汇总": expected,
                }
            )
        inventory_value = number_value(fields.get("库存总价值"))
        totals["标准商品名称累积入库数量"] += standard_qty
        totals["需求占用数量"] += number_value(fields.get("需求占用数量"))
        totals["剩余库存"] += number_value(fields.get("剩余库存"))
        totals["库存总价值"] += inventory_value
        totals["库存进货总价"] += number_value(fields.get("库存进货总价"))
        if inventory_value >= 0:
            totals["正库存总价"] += inventory_value
        else:
            totals["缺货/预售总价"] += inventory_value

    update_log_path = OUT_DIR / f"sku_name_updates_{stamp}.json"
    update_log_path.write_text(
        json.dumps(
            {
                "updated_count": len(sku_name_updates),
                "updates": sku_name_updates,
                "conflicts_count": len(sku_name_conflicts),
                "conflicts": sku_name_conflicts,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    result = {
        "field_backup": str(backup_path),
        "sku_name_update_log": str(update_log_path),
        "sku_names_aligned_count": len(sku_name_updates),
        "sku_name_conflicts_count": len(sku_name_conflicts),
        "standard_name_inbound_field": {
            "field_name": standard_inbound["field_name"],
            "field_id": standard_inbound["field_id"],
        },
        "updated_fields": [
            {"field_name": sku_demand["field_name"], "field_id": sku_demand["field_id"]},
            {"field_name": sku_remaining["field_name"], "field_id": sku_remaining["field_id"]},
            {"field_name": sku_inbound_value["field_name"], "field_id": sku_inbound_value["field_id"]},
            {"field_name": sku_inventory_value["field_name"], "field_id": sku_inventory_value["field_id"]},
        ],
        "mismatch_sample_after_wait": mismatch_sample,
        "totals_after_update": {key: round(value, 2) for key, value in totals.items()},
        "formulas": {
            "demand": demand_expr,
            "standard_name_inbound": standard_inbound_expr,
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
