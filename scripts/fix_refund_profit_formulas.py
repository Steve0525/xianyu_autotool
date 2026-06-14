import json
import time
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
ORDER = "tblLu9VwlHhUGuMq"
OUT_DIR = Path("data/feishu_backups/partial_refund_case")


def field_by_name(fields, name):
    return next((field for field in fields if field.get("field_name") == name), None)


def require_field(fields, name):
    field = field_by_name(fields, name)
    if not field:
        raise RuntimeError(f"Missing field: {name}")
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


def update_formula(field, expression, formatter="0.00"):
    request_json(
        "PUT",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/fields/{field['field_id']}",
        body={"field_name": field["field_name"], "type": 20, "property": formula_property(expression, formatter)},
    )
    time.sleep(1)


def val(field):
    return f"bitable::$table[{ORDER}].$field[{field['field_id']}]"


def zero_if_blank(field):
    expr = val(field)
    return f"IF(ISBLANK({expr}),0,{expr})"


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/fields?page_size=100")
    backup = {
        "fields": [
            field for field in fields
            if field.get("field_name") in {"【算】订单实际利润", "利润率"}
        ]
    }
    backup_path = OUT_DIR / f"refund_profit_formula_backup_{stamp}.json"
    backup_path.write_text(json.dumps(backup, ensure_ascii=False, indent=2), encoding="utf-8")

    net = require_field(fields, "【算】订单净收入")
    actual_cost = require_field(fields, "【算】订单实际总成本")
    freight = require_field(fields, "运费")
    other = require_field(fields, "其他费用")
    actual_profit = require_field(fields, "【算】订单实际利润")
    gross_profit = require_field(fields, "毛利润")
    profit_rate = require_field(fields, "利润率")

    actual_profit_expr = (
        f"{zero_if_blank(net)}"
        f"-{zero_if_blank(actual_cost)}"
        f"-{zero_if_blank(freight)}"
        f"-{zero_if_blank(other)}"
    )
    profit_rate_expr = (
        f"IF({zero_if_blank(net)}<=0,0,"
        f"{zero_if_blank(gross_profit)}/{zero_if_blank(net)})"
    )
    update_formula(actual_profit, actual_profit_expr, "0.00")
    update_formula(profit_rate, profit_rate_expr, "0.00")

    result = {
        "backup": str(backup_path),
        "updated": ["【算】订单实际利润", "利润率"],
        "actual_profit_formula": actual_profit_expr,
        "profit_rate_formula": profit_rate_expr,
    }
    result_path = OUT_DIR / f"refund_profit_formula_result_{stamp}.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
