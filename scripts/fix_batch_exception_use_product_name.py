import json
import sys
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND_TABLE = "tblVxO6jdNT9Q25Z"
OUTBOUND_TABLE = "tblYdrsbDiXLrkhy"
OUT_DIR = Path("data/feishu_backups/remove_standard_sku_migration_fields")


def field_by_name(fields, name):
    return next((field for field in fields if field.get("field_name") == name), None)


def require_field(fields, name):
    field = field_by_name(fields, name)
    if not field:
        raise RuntimeError(f"Missing field: {name}")
    return field


def formula_property(expression, formatter="", data_type=1):
    if data_type == 1:
        return {
            "formula_expression": expression,
            "formatter": formatter,
        }
    return {
        "formula_expression": expression,
        "formatter": formatter,
        "type": {
            "data_type": data_type,
            "ui_type": "Text" if data_type == 1 else "Number",
            "ui_property": {"formatter": formatter},
        },
    }


def create_or_update_formula(table_id, fields, name, expression, formatter="", data_type=1):
    body = {"field_name": name, "type": 20, "property": formula_property(expression, formatter, data_type)}
    existing = field_by_name(fields, name)
    if existing:
        request_json("PUT", f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields/{existing['field_id']}", body=body)
        return existing
    data = request_json("POST", f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields", body=body)
    field = data.get("field") or data
    fields.append(field)
    return field


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND_TABLE}/fields?page_size=100")
    inbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND_TABLE}/fields?page_size=100")
    backup_path = OUT_DIR / f"batch_exception_backup_before_name_formula_{stamp}.json"
    backup_path.write_text(
        json.dumps({"outbound_fields": outbound_fields, "inbound_fields": inbound_fields}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    out_batch = require_field(outbound_fields, "出库批次")
    out_product = require_field(outbound_fields, "商品名称")
    out_status = require_field(outbound_fields, "【填】库存处理状态")
    batch_remaining = require_field(outbound_fields, "批次剩余数量")
    batch_exception = require_field(outbound_fields, "批次异常提示")
    inbound_standard_name = require_field(inbound_fields, "标准商品名称")

    batch_name_expr = (
        f"bitable::$table[{OUTBOUND_TABLE}].$field[{out_batch['field_id']}]."
        f"$column[{inbound_standard_name['field_id']}]"
    )
    batch_name = create_or_update_formula(
        OUTBOUND_TABLE,
        outbound_fields,
        "批次商品名称",
        batch_name_expr,
        "",
        1,
    )

    missing_allowed = ["已取消不扣库", "已退款取消", "无需扣库"]
    allowed_expr = ",".join(
        f'bitable::$table[{OUTBOUND_TABLE}].$field[{out_status["field_id"]}]="{status}"' for status in missing_allowed
    )
    exception_expr = (
        f"IF(AND(ISBLANK(bitable::$table[{OUTBOUND_TABLE}].$field[{out_batch['field_id']}]),"
        f"NOT(OR({allowed_expr}))),"
        f"\"未选择出库批次\","
        f"IF(AND(NOT(ISBLANK(bitable::$table[{OUTBOUND_TABLE}].$field[{out_batch['field_id']}])),"
        f"bitable::$table[{OUTBOUND_TABLE}].$field[{out_product['field_id']}]"
        f"<>bitable::$table[{OUTBOUND_TABLE}].$field[{batch_name['field_id']}]),"
        f"\"商品名称与出库批次不一致\","
        f"IF(bitable::$table[{OUTBOUND_TABLE}].$field[{batch_remaining['field_id']}]<0,"
        f"\"该批次已被超额出库\",\"正常\")))"
    )
    request_json(
        "PUT",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND_TABLE}/fields/{batch_exception['field_id']}",
        body={
            "field_name": batch_exception["field_name"],
            "type": 20,
            "property": {"formula_expression": exception_expr, "formatter": ""},
        },
    )

    result = {
        "backup": str(backup_path),
        "batch_name_field": {"field_name": batch_name["field_name"], "field_id": batch_name["field_id"]},
        "updated_exception_field": {"field_name": batch_exception["field_name"], "field_id": batch_exception["field_id"]},
        "exception_formula": exception_expr,
    }
    result_path = OUT_DIR / f"batch_exception_name_formula_result_{stamp}.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
