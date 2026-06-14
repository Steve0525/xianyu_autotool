import json
import time
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND = "tblYdrsbDiXLrkhy"
ORDER = "tblLu9VwlHhUGuMq"
OUT_DIR = Path("data/feishu_backups/partial_refund_case")


REFUNDS = {
    "O-08232": {"refund": 80, "inventory_status": "已退回入库", "remark": "客户凶恶哈欠女部分退款，扑克小卡退款80"},
    "O-08043": {"refund": 40, "inventory_status": "已退款取消", "remark": "客户凶恶哈欠女部分退款，流沙麻将春日款退款40"},
}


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


def field_by_name(fields, name):
    return next((field for field in fields if field.get("field_name") == name), None)


def require_field(fields, name):
    field = field_by_name(fields, name)
    if not field:
        raise RuntimeError(f"Missing field: {name}")
    return field


def number_property(formatter="0.00"):
    return {"formatter": formatter}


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


def ensure_number_field(table_id, fields, name):
    existing = field_by_name(fields, name)
    if existing:
        return existing, False
    data = request_json(
        "POST",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields",
        body={"field_name": name, "type": 2, "property": number_property("0.00")},
    )
    time.sleep(1)
    return (data.get("field") or data), True


def ensure_text_field(table_id, fields, name):
    existing = field_by_name(fields, name)
    if existing:
        return existing, False
    data = request_json(
        "POST",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields",
        body={"field_name": name, "type": 1},
    )
    time.sleep(1)
    return (data.get("field") or data), True


def ensure_formula_field(table_id, fields, name, expression, formatter="0.00"):
    existing = field_by_name(fields, name)
    if existing:
        update_formula(table_id, existing, expression, formatter)
        return existing, False
    data = request_json(
        "POST",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields",
        body={"field_name": name, "type": 20, "property": formula_property(expression, formatter)},
    )
    time.sleep(1)
    return (data.get("field") or data), True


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
    time.sleep(1)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    order_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/fields?page_size=100")
    outbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    order_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/records?page_size=500")

    backup = {
        "outbound_fields": outbound_fields,
        "order_fields": order_fields,
        "target_outbound_records": [],
        "target_order_records": [],
    }

    line_field = require_field(outbound_fields, "订单明细编号")
    order_link_field = require_field(outbound_fields, "订单表")
    order_children_field = require_field(order_fields, "子订单编号")
    order_no_field = require_field(order_fields, "订单编号")

    out_refund, created_out_refund = ensure_number_field(OUTBOUND, outbound_fields, "【填】退款金额")
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    out_note, created_out_note = ensure_text_field(OUTBOUND, outbound_fields, "【填】售后备注")
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    out_refund = require_field(outbound_fields, "【填】退款金额")
    out_note = require_field(outbound_fields, "【填】售后备注")

    order_refund_expr = (
        f"bitable::$table[{OUTBOUND}]"
        f".FILTER(CurrentValue.$column[{line_field['field_id']}].CONTAIN("
        f"bitable::$table[{ORDER}].$field[{order_children_field['field_id']}]))"
        f".$column[{out_refund['field_id']}].LISTCOMBINE().SUM()"
    )
    order_refund, created_order_refund = ensure_formula_field(ORDER, order_fields, "【算】退款金额", order_refund_expr, "0.00")
    order_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/fields?page_size=100")
    order_refund = require_field(order_fields, "【算】退款金额")

    sale = require_field(order_fields, "售价")
    net_income_expr = (
        f"bitable::$table[{ORDER}].$field[{sale['field_id']}]"
        f"-bitable::$table[{ORDER}].$field[{order_refund['field_id']}]"
    )
    net_income, created_net_income = ensure_formula_field(ORDER, order_fields, "【算】订单净收入", net_income_expr, "0.00")
    order_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/fields?page_size=100")
    net_income = require_field(order_fields, "【算】订单净收入")

    status = require_field(order_fields, "订单状态")
    actual_total_cost = require_field(order_fields, "【算】订单实际总成本")
    freight = require_field(order_fields, "运费")
    other_fee = require_field(order_fields, "其他费用")
    actual_profit = require_field(order_fields, "【算】订单实际利润")
    order_cost = require_field(order_fields, "订单成本")
    gross_profit = require_field(order_fields, "毛利润")
    profit_rate = require_field(order_fields, "利润率")

    actual_profit_expr = (
        f"IF(OR(bitable::$table[{ORDER}].$field[{status['field_id']}]=\\\"订单取消\\\","
        f"bitable::$table[{ORDER}].$field[{status['field_id']}]=\\\"已退款\\\"),"
        f"\\\"取消单\\\","
        f"bitable::$table[{ORDER}].$field[{net_income['field_id']}]"
        f"-bitable::$table[{ORDER}].$field[{actual_total_cost['field_id']}]"
        f"-bitable::$table[{ORDER}].$field[{freight['field_id']}]"
        f"-bitable::$table[{ORDER}].$field[{other_fee['field_id']}])"
    )
    gross_profit_expr = (
        f"bitable::$table[{ORDER}].$field[{net_income['field_id']}]"
        f"-bitable::$table[{ORDER}].$field[{order_cost['field_id']}]"
    )
    profit_rate_expr = (
        f"IF(bitable::$table[{ORDER}].$field[{net_income['field_id']}]=0,0,"
        f"bitable::$table[{ORDER}].$field[{gross_profit['field_id']}]"
        f"/bitable::$table[{ORDER}].$field[{net_income['field_id']}])"
    )

    update_formula(ORDER, actual_profit, actual_profit_expr, "0.00")
    update_formula(ORDER, gross_profit, gross_profit_expr, "0.00")
    update_formula(ORDER, profit_rate, profit_rate_expr, "0.00")

    outbound_by_line = {text_value((record.get("fields") or {}).get("订单明细编号")): record for record in outbound_records}
    target_order_ids = set()
    outbound_updates = []
    for line, payload in REFUNDS.items():
        record = outbound_by_line.get(line)
        if not record:
            raise RuntimeError(f"Missing outbound line: {line}")
        fields = record.get("fields") or {}
        backup["target_outbound_records"].append(record)
        for item in fields.get("订单表") or []:
            if isinstance(item, dict):
                target_order_ids.update(item.get("record_ids") or [])
        old_note = text_value(fields.get("【填】售后备注"))
        new_note = payload["remark"] if not old_note else f"{old_note}；{payload['remark']}"
        outbound_updates.append(
            {
                "record_id": record["record_id"],
                "fields": {
                    "【填】退款金额": payload["refund"],
                    "【填】售后备注": new_note,
                    "【填】库存处理状态": payload["inventory_status"],
                },
            }
        )

    order_updates = []
    for record in order_records:
        if record["record_id"] not in target_order_ids:
            continue
        backup["target_order_records"].append(record)
        fields = record.get("fields") or {}
        order_no = text_value(fields.get("订单编号"))
        # CO-03383 had used 其他费用=80 to carry this refund. Move it into the explicit refund field.
        if order_no == "CO-03383" and text_value(fields.get("其他费用")) in {"80", "80.0", "80.00"}:
            order_updates.append({"record_id": record["record_id"], "fields": {"其他费用": 0}})

    backup_path = OUT_DIR / f"partial_refund_backup_{stamp}.json"
    backup_path.write_text(json.dumps(backup, ensure_ascii=False, indent=2), encoding="utf-8")

    if outbound_updates:
        request_json(
            "POST",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records/batch_update",
            body={"records": outbound_updates},
        )
        time.sleep(1)
    if order_updates:
        request_json(
            "POST",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/records/batch_update",
            body={"records": order_updates},
        )
        time.sleep(1)

    result = {
        "backup": str(backup_path),
        "created_fields": {
            "outbound_refund": created_out_refund,
            "outbound_after_sale_note": created_out_note,
            "order_refund": created_order_refund,
            "order_net_income": created_net_income,
        },
        "updated_outbound_lines": list(REFUNDS.keys()),
        "updated_order_records": [item["record_id"] for item in order_updates],
        "formula_updates": ["【算】订单实际利润", "毛利润", "利润率"],
    }
    result_path = OUT_DIR / f"partial_refund_result_{stamp}.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
