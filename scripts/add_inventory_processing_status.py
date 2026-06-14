import argparse
import json
import sys

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND = "tblVxO6jdNT9Q25Z"
OUTBOUND = "tblYdrsbDiXLrkhy"
ORDER = "tblLu9VwlHhUGuMq"

STATUS_OPTIONS = [
    "待确认",
    "预占库存",
    "已分拣",
    "已发货扣库",
    "已完成",
    "已取消不扣库",
    "已退款取消",
    "已退回入库",
    "无需扣库",
]

CANCEL_STATUS = ["已取消不扣库", "已退款取消", "无需扣库"]


def field_by_name(fields, name):
    return next((field for field in fields if field.get("field_name") == name), None)


def require_field(fields, name):
    field = field_by_name(fields, name)
    if not field:
        raise RuntimeError(f"Missing field: {name}")
    return field


def formula_property(expression, formatter="0", data_type=2):
    prop = {
        "formula_expression": expression,
        "formatter": formatter,
    }
    if data_type == 2:
        prop["type"] = {
            "data_type": data_type,
            "ui_type": "Number",
            "ui_property": {"formatter": formatter},
        }
    return prop


def select_property(options):
    colors = [0, 1, 2, 3, 4, 5, 6, 7, 8]
    return {"options": [{"name": name, "color": colors[index % len(colors)]} for index, name in enumerate(options)]}


def create_field(table_id, fields, name, field_type, property_=None, apply=False):
    existing = field_by_name(fields, name)
    if existing:
        return existing
    body = {"field_name": name, "type": field_type}
    if property_ is not None:
        body["property"] = property_
    if not apply:
        print(f"DRY-RUN create field: {name}")
        return {"field_name": name, "field_id": f"DRY_{name}", "type": field_type, "property": property_}
    data = request_json("POST", f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields", body=body)
    field = data.get("field") or data
    fields.append(field)
    print(f"Created field: {name}")
    return field


def update_formula(table_id, field, name, expression, formatter="0", data_type=2, apply=False):
    prop = formula_property(expression, formatter, data_type)
    body = {"field_name": name, "type": 20, "property": prop}
    if not apply:
        print(f"DRY-RUN update formula: {name}")
        return
    request_json("PUT", f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields/{field['field_id']}", body=body)
    print(f"Updated formula: {name}")


def ensure_formula(table_id, fields, name, expression, formatter="0", data_type=2, apply=False):
    field = field_by_name(fields, name)
    if not field:
        return create_field(table_id, fields, name, 20, formula_property(expression, formatter, data_type), apply)
    update_formula(table_id, field, name, expression, formatter, data_type, apply)
    return field


def text_value(value):
    if value is None:
        return ""
    if isinstance(value, list):
        return " ".join(text_value(item) for item in value)
    if isinstance(value, dict):
        for key in ("text", "name", "value"):
            if key in value:
                return text_value(value[key])
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def option_name_map(field):
    result = {}
    for option in (field.get("property") or {}).get("options") or []:
        option_id = option.get("id")
        name = option.get("name")
        if option_id and name:
            result[option_id] = name
    return result


def option_text(value, option_map):
    if isinstance(value, list):
        return " ".join(option_map.get(str(item), str(item)) for item in value)
    return option_map.get(str(value), text_value(value))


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


def batch_update(table_id, updates, label, apply):
    if not updates:
        return
    if not apply:
        print(f"DRY-RUN update records: {label} {len(updates)}")
        return
    for start in range(0, len(updates), 500):
        chunk = updates[start : start + 500]
        request_json("POST", f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/records/batch_update", body={"records": chunk})
        print(f"{label}: {min(start + 500, len(updates))}/{len(updates)}")


def status_from_order(order_status):
    if order_status in ("订单取消",):
        return "已取消不扣库"
    if order_status in ("确认签收",):
        return "已完成"
    if order_status in ("已发货", "部分发货"):
        return "已发货扣库"
    if order_status in ("已分拣", "已打包", "已发视频"):
        return "已分拣"
    if order_status in ("收到订单", "暂时不发", "预售", "缺货等待"):
        return "预占库存"
    if order_status in ("自留",):
        return "无需扣库"
    return "待确认"


def create_view(table_id, view_name, apply):
    existing = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/views?page_size=100")
    if any(view.get("view_name") == view_name for view in existing):
        return True
    if not apply:
        print(f"DRY-RUN create view: {view_name}")
        return True
    try:
        request_json(
            "POST",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/views",
            body={"view_name": view_name, "view_type": "grid"},
        )
        print(f"Created view: {view_name}")
        return True
    except Exception as exc:
        print(f"View create skipped: {view_name}: {exc}")
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--validate", action="store_true")
    args = parser.parse_args()

    inbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/fields?page_size=100")
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    order_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/fields?page_size=100")

    in_id = require_field(inbound_fields, "入库ID")
    in_qty = require_field(inbound_fields, "入库数量")
    old_out = require_field(inbound_fields, "【算】已出库数量")
    remaining = require_field(inbound_fields, "剩余数量")
    out_batch = require_field(outbound_fields, "出库批次")
    out_qty = require_field(outbound_fields, "出库数量")
    out_cost = require_field(outbound_fields, "批次实际单件成本")
    out_batch_remaining = require_field(outbound_fields, "批次剩余数量")
    out_alert = require_field(outbound_fields, "批次异常提示")
    out_sku_match = require_field(outbound_fields, "批次SKU一致性")
    order_link = require_field(outbound_fields, "订单表")
    order_child_no = require_field(order_fields, "子订单编号")
    order_price = require_field(order_fields, "售价")
    order_ship_fee = require_field(order_fields, "运费")
    order_other_fee = require_field(order_fields, "其他费用")
    order_status = require_field(order_fields, "订单状态")
    order_status_options = option_name_map(order_status)

    status = create_field(OUTBOUND, outbound_fields, "【填】库存处理状态", 3, select_property(STATUS_OPTIONS), args.apply)
    locked = ensure_formula(
        OUTBOUND,
        outbound_fields,
        "【算】锁定数量",
        f"IF(OR(bitable::$table[{OUTBOUND}].$field[{status['field_id']}]=\"预占库存\",bitable::$table[{OUTBOUND}].$field[{status['field_id']}]=\"已分拣\"),bitable::$table[{OUTBOUND}].$field[{out_qty['field_id']}],0)",
        "0",
        2,
        args.apply,
    )
    effective = ensure_formula(
        OUTBOUND,
        outbound_fields,
        "【算】有效扣减数量",
        f"IF(OR(bitable::$table[{OUTBOUND}].$field[{status['field_id']}]=\"已发货扣库\",bitable::$table[{OUTBOUND}].$field[{status['field_id']}]=\"已完成\"),bitable::$table[{OUTBOUND}].$field[{out_qty['field_id']}],0)",
        "0",
        2,
        args.apply,
    )
    estimated_cost = ensure_formula(
        OUTBOUND,
        outbound_fields,
        "【算】预估出库成本",
        f"bitable::$table[{OUTBOUND}].$field[{out_qty['field_id']}]*bitable::$table[{OUTBOUND}].$field[{out_cost['field_id']}]",
        "0.00",
        2,
        args.apply,
    )
    actual_cost = ensure_formula(
        OUTBOUND,
        outbound_fields,
        "【算】实际出库成本",
        f"bitable::$table[{OUTBOUND}].$field[{effective['field_id']}]*bitable::$table[{OUTBOUND}].$field[{out_cost['field_id']}]",
        "0.00",
        2,
        args.apply,
    )

    shipped_expr = (
        f"bitable::$table[{OUTBOUND}]"
        f".FILTER(CurrentValue.$column[{out_batch['field_id']}].CONTAIN(bitable::$table[{INBOUND}].$field[{in_id['field_id']}]))"
        f".$column[{effective['field_id']}].LISTCOMBINE().SUM()"
    )
    update_formula(INBOUND, old_out, "【算】已出库数量", shipped_expr, "0", 2, args.apply)

    locked_expr = (
        f"bitable::$table[{OUTBOUND}]"
        f".FILTER(CurrentValue.$column[{out_batch['field_id']}].CONTAIN(bitable::$table[{INBOUND}].$field[{in_id['field_id']}]))"
        f".$column[{locked['field_id']}].LISTCOMBINE().SUM()"
    )
    inbound_locked = ensure_formula(INBOUND, inbound_fields, "【算】已锁定数量", locked_expr, "0", 2, args.apply)

    update_formula(
        INBOUND,
        remaining,
        "剩余数量",
        f"bitable::$table[{INBOUND}].$field[{in_qty['field_id']}]-bitable::$table[{INBOUND}].$field[{old_out['field_id']}]",
        "0",
        2,
        args.apply,
    )
    available = ensure_formula(
        INBOUND,
        inbound_fields,
        "【算】可售剩余数量",
        f"bitable::$table[{INBOUND}].$field[{in_qty['field_id']}]-bitable::$table[{INBOUND}].$field[{old_out['field_id']}]-bitable::$table[{INBOUND}].$field[{inbound_locked['field_id']}]",
        "0",
        2,
        args.apply,
    )
    ensure_formula(
        INBOUND,
        inbound_fields,
        "【查】库存异常提示",
        f"IF(OR(bitable::$table[{INBOUND}].$field[{available['field_id']}]<0,bitable::$table[{INBOUND}].$field[{old_out['field_id']}]+bitable::$table[{INBOUND}].$field[{inbound_locked['field_id']}]>bitable::$table[{INBOUND}].$field[{in_qty['field_id']}]),\"库存异常\",\"正常\")",
        "",
        1,
        args.apply,
    )

    update_formula(
        OUTBOUND,
        out_batch_remaining,
        "批次剩余数量",
        f"bitable::$table[{OUTBOUND}].$field[{out_batch['field_id']}].$column[{remaining['field_id']}]",
        "0",
        2,
        args.apply,
    )
    ensure_formula(
        OUTBOUND,
        outbound_fields,
        "【算】批次可售剩余数量",
        f"bitable::$table[{OUTBOUND}].$field[{out_batch['field_id']}].$column[{available['field_id']}]",
        "0",
        2,
        args.apply,
    )
    update_formula(
        OUTBOUND,
        out_alert,
        "批次异常提示",
        f"IF(AND(ISBLANK(bitable::$table[{OUTBOUND}].$field[{out_batch['field_id']}]),NOT(OR(bitable::$table[{OUTBOUND}].$field[{status['field_id']}]=\"已取消不扣库\",bitable::$table[{OUTBOUND}].$field[{status['field_id']}]=\"已退款取消\",bitable::$table[{OUTBOUND}].$field[{status['field_id']}]=\"无需扣库\"))),\"未选择出库批次\",IF(bitable::$table[{OUTBOUND}].$field[{out_sku_match['field_id']}]=\"不一致\",\"SKU与出库批次不一致\",IF(bitable::$table[{OUTBOUND}].$field[{out_batch_remaining['field_id']}]<0,\"该批次已被超额出库\",\"正常\")))",
        "",
        1,
        args.apply,
    )

    actual_order_cost_expr = (
        f"bitable::$table[{OUTBOUND}]"
        f".FILTER(CurrentValue.$column[fldUyCtwCE].CONTAIN(bitable::$table[{ORDER}].$field[{order_child_no['field_id']}]))"
        f".$column[{actual_cost['field_id']}].LISTCOMBINE().SUM()"
    )
    estimated_order_cost_expr = (
        f"bitable::$table[{OUTBOUND}]"
        f".FILTER(CurrentValue.$column[fldUyCtwCE].CONTAIN(bitable::$table[{ORDER}].$field[{order_child_no['field_id']}]))"
        f".$column[{estimated_cost['field_id']}].LISTCOMBINE().SUM()"
    )
    actual_order_cost = ensure_formula(ORDER, order_fields, "【算】订单实际总成本", actual_order_cost_expr, "0.00", 2, args.apply)
    ensure_formula(ORDER, order_fields, "【算】订单预估总成本", estimated_order_cost_expr, "0.00", 2, args.apply)
    ensure_formula(
        ORDER,
        order_fields,
        "【算】订单实际利润",
        f"IF(OR(bitable::$table[{ORDER}].$field[{order_status['field_id']}]=\"订单取消\",bitable::$table[{ORDER}].$field[{order_status['field_id']}]=\"已退款\"),\"取消单\",bitable::$table[{ORDER}].$field[{order_price['field_id']}]-bitable::$table[{ORDER}].$field[{actual_order_cost['field_id']}]-bitable::$table[{ORDER}].$field[{order_ship_fee['field_id']}]-bitable::$table[{ORDER}].$field[{order_other_fee['field_id']}])",
        "",
        1,
        args.apply,
    )

    outbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    status_updates = []
    status_counts = {}
    for record in outbound_records:
        fields = record.get("fields") or {}
        current = text_value(fields.get("【填】库存处理状态"))
        if current:
            continue
        mapped = status_from_order(option_text(fields.get("订单状态"), order_status_options))
        status_counts[mapped] = status_counts.get(mapped, 0) + 1
        status_updates.append({"record_id": record["record_id"], "fields": {"【填】库存处理状态": mapped}})
    batch_update(OUTBOUND, status_updates, "Filled inventory processing status", args.apply)

    created_views = [
        create_view(OUTBOUND, "取消/退款出库视图", args.apply),
        create_view(OUTBOUND, "预占库存视图", args.apply),
        create_view(INBOUND, "库存异常视图", args.apply),
        create_view(OUTBOUND, "库存异常视图", args.apply),
    ]

    result = {
        "apply": args.apply,
        "status_fill_count": len(status_updates),
        "status_fill_breakdown": status_counts,
        "views_created_or_existing": sum(1 for value in created_views if value),
    }

    if args.validate:
        inbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500")
        negative_available = []
        negative_remaining = []
        no_batch_active = []
        for record in inbound_records:
            fields = record.get("fields") or {}
            if number_value(fields.get("【算】可售剩余数量")) < 0:
                negative_available.append(fields.get("入库ID"))
            if number_value(fields.get("剩余数量")) < 0:
                negative_remaining.append(fields.get("入库ID"))
        for record in all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500"):
            fields = record.get("fields") or {}
            active_status = text_value(fields.get("【填】库存处理状态"))
            if not fields.get("出库批次") and active_status not in CANCEL_STATUS:
                no_batch_active.append(fields.get("订单明细编号"))
        result.update(
            {
                "negative_available_count": len(negative_available),
                "negative_available_sample": negative_available[:20],
                "negative_remaining_count": len(negative_remaining),
                "negative_remaining_sample": negative_remaining[:20],
                "active_no_batch_count": len(no_batch_active),
                "active_no_batch_sample": no_batch_active[:20],
            }
        )

    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
