import json
import sys
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
ORDER_TABLE_ID = "tblLu9VwlHhUGuMq"
OUT_DIR = Path("data/feishu_backups/effective_order_sale")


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
    net = by_name.get("【算】订单净收入")
    effective = by_name.get("【算】有效订单售价")
    if not net or not effective:
        raise RuntimeError("缺少【算】订单净收入或【算】有效订单售价")

    expression = f"bitable::$table[{ORDER_TABLE_ID}].$field[{effective['field_id']}]"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    backup_path = OUT_DIR / f"order_net_income_formula_backup_{stamp}.json"
    backup_path.write_text(
        json.dumps({"net_income": net, "effective_order_sale": effective}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    request_json(
        "PUT",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER_TABLE_ID}/fields/{net['field_id']}",
        body={"field_name": "【算】订单净收入", "type": 20, "property": formula_property(expression)},
    )

    print(
        json.dumps(
            {
                "updated": "【算】订单净收入",
                "field_id": net["field_id"],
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
