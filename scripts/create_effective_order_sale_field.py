import json
import sys
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
ORDER_TABLE_ID = "tblLu9VwlHhUGuMq"
OUT_DIR = Path("data/feishu_backups/effective_order_sale")


FIELD_NAME = "【算】有效订单售价"


def formula_property(expression, formatter="0.00"):
    return {
        "formatter": formatter,
        "formula_expression": expression,
        "type": {
            "data_type": 2,
            "ui_type": "Number",
            "ui_property": {"formatter": formatter},
        },
    }


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER_TABLE_ID}/fields?page_size=100")
    by_name = {field.get("field_name"): field for field in fields}
    required = ["订单状态", "售价", "【算】退款金额"]
    missing = [name for name in required if name not in by_name]
    if missing:
        raise RuntimeError(f"缺少字段: {missing}")

    status = by_name["订单状态"]["field_id"]
    sale = by_name["售价"]["field_id"]
    refund = by_name["【算】退款金额"]["field_id"]
    table = ORDER_TABLE_ID
    expression = (
        f"IF(OR("
        f"bitable::$table[{table}].$field[{status}]=\"已取消\","
        f"bitable::$table[{table}].$field[{status}]=\"已退款\","
        f"bitable::$table[{table}].$field[{status}]=\"退款关闭\","
        f"bitable::$table[{table}].$field[{status}]=\"交易关闭\""
        f"),0,"
        f"IF(ISBLANK(bitable::$table[{table}].$field[{sale}]),0,bitable::$table[{table}].$field[{sale}])"
        f"-IF(ISBLANK(bitable::$table[{table}].$field[{refund}]),0,bitable::$table[{table}].$field[{refund}])"
        f")"
    )

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    backup_path = OUT_DIR / f"effective_order_sale_backup_{stamp}.json"
    existing = by_name.get(FIELD_NAME)
    backup_path.write_text(
        json.dumps({"existing_field": existing, "required_fields": {name: by_name[name] for name in required}}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    body = {"field_name": FIELD_NAME, "type": 20, "property": formula_property(expression)}
    if existing:
        request_json(
            "PUT",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER_TABLE_ID}/fields/{existing['field_id']}",
            body=body,
        )
        action = "updated"
        field_id = existing["field_id"]
    else:
        data = request_json(
            "POST",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER_TABLE_ID}/fields",
            body=body,
        )
        field = data.get("field") or data
        action = "created"
        field_id = field.get("field_id")

    print(
        json.dumps(
            {
                "action": action,
                "field_name": FIELD_NAME,
                "field_id": field_id,
                "formula": expression,
                "backup": str(backup_path),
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
