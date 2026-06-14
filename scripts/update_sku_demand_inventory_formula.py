import json
import sys
import time
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
SKU_TABLE = "tblEuHjWUyEMAlmP"
OUTBOUND_TABLE = "tblYdrsbDiXLrkhy"

OUT_DIR = Path("data/feishu_backups/sku_demand_inventory_update")


def field_by_name(fields, name):
    return next((field for field in fields if field.get("field_name") == name), None)


def require_field(fields, name):
    field = field_by_name(fields, name)
    if not field:
        raise RuntimeError(f"Missing field: {name}")
    return field


def formula_property(expression, formatter="0.0"):
    return {
        "formula_expression": expression,
        "formatter": formatter,
        "type": {
            "data_type": 2,
            "ui_type": "Number",
            "ui_property": {"formatter": formatter},
        },
    }


def update_formula(table_id, field_id, field_name, expression, formatter="0.0"):
    request_json(
        "PUT",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields/{field_id}",
        body={
            "field_name": field_name,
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
        if len(value) == 1:
            return number_value(value[0])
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
        return json.dumps(value, ensure_ascii=False)
    return str(value).strip()


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    sku_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE}/fields?page_size=100")
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND_TABLE}/fields?page_size=100")

    backup = {
        "sku_fields": sku_fields,
        "outbound_fields": outbound_fields,
    }
    backup_path = OUT_DIR / f"field_backup_before_demand_inventory_{stamp}.json"
    backup_path.write_text(json.dumps(backup, ensure_ascii=False, indent=2), encoding="utf-8")

    sku_in_qty = require_field(sku_fields, "累积入库数量")
    sku_out_qty = field_by_name(sku_fields, "需求占用数量") or require_field(sku_fields, "累积出库数量")
    sku_remaining = require_field(sku_fields, "剩余库存")
    sku_no = require_field(sku_fields, "货品编号(引）")
    sku_activity = require_field(sku_fields, "活动/快闪店名称")
    sku_role = require_field(sku_fields, "角色")

    out_sku_no = require_field(outbound_fields, "货品编号")
    out_activity = require_field(outbound_fields, "活动/快闪店名称")
    out_role = require_field(outbound_fields, "角色")
    out_qty = require_field(outbound_fields, "出库数量")
    out_status = require_field(outbound_fields, "【填】库存处理状态")

    excluded_statuses = ["已取消不扣库", "已退款取消", "已退回入库", "无需扣库"]
    excluded_expr = ",".join(
        f'CurrentValue.$column[{out_status["field_id"]}]="{status}"' for status in excluded_statuses
    )
    demand_expr = (
        f"bitable::$table[{OUTBOUND_TABLE}]"
        f".FILTER("
        f"CurrentValue.$column[{out_sku_no['field_id']}]=bitable::$table[{SKU_TABLE}].$field[{sku_no['field_id']}]"
        f"&&CurrentValue.$column[{out_activity['field_id']}]=bitable::$table[{SKU_TABLE}].$field[{sku_activity['field_id']}]"
        f"&&CurrentValue.$column[{out_role['field_id']}]=bitable::$table[{SKU_TABLE}].$field[{sku_role['field_id']}]"
        f"&&NOT(OR({excluded_expr}))"
        f").$column[{out_qty['field_id']}].LISTCOMBINE().SUM()"
    )
    remaining_expr = (
        f"bitable::$table[{SKU_TABLE}].$field[{sku_in_qty['field_id']}]"
        f"-bitable::$table[{SKU_TABLE}].$field[{sku_out_qty['field_id']}]"
    )

    update_formula(SKU_TABLE, sku_out_qty["field_id"], "需求占用数量", demand_expr, "0.0")
    time.sleep(1)
    update_formula(SKU_TABLE, sku_remaining["field_id"], "剩余库存", remaining_expr, "0.0")

    time.sleep(8)
    sku_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE}/records?page_size=500")
    negative_rows = []
    for record in sku_records:
        fields = record.get("fields") or {}
        remaining = number_value(fields.get("剩余库存"))
        if remaining < 0:
            negative_rows.append(
                {
                    "record_id": record["record_id"],
                    "货品编号": text_value(fields.get("货品编号(引）")),
                    "货品名称": text_value(fields.get("货品名称")),
                    "活动/快闪店名称": text_value(fields.get("活动/快闪店名称")),
                    "角色": text_value(fields.get("角色")),
                    "累积入库数量": number_value(fields.get("累积入库数量")),
                    "需求占用数量": number_value(fields.get("需求占用数量")),
                    "剩余库存": remaining,
                }
            )

    negative_path = OUT_DIR / f"negative_sku_inventory_after_update_{stamp}.json"
    negative_path.write_text(json.dumps(negative_rows, ensure_ascii=False, indent=2), encoding="utf-8")

    result = {
        "field_backup": str(backup_path),
        "negative_sku_inventory": str(negative_path),
        "updated_fields": [
            {"field": "需求占用数量", "field_id": sku_out_qty["field_id"]},
            {"field": "剩余库存", "field_id": sku_remaining["field_id"]},
        ],
        "negative_sku_count": len(negative_rows),
        "negative_total_qty": round(sum(abs(row["剩余库存"]) for row in negative_rows), 2),
        "demand_formula": demand_expr,
        "remaining_formula": remaining_expr,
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
