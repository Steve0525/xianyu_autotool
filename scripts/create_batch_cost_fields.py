import json
import sys
import urllib.request
from pathlib import Path


BASE_URL = "https://open.feishu.cn/open-apis"
APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND = "tblVxO6jdNT9Q25Z"
OUTBOUND = "tblYdrsbDiXLrkhy"
ORDER = "tblLu9VwlHhUGuMq"


def request_json(method, path, token, body=None):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        f"{BASE_URL}{path}",
        data=data,
        method=method,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if payload.get("code") != 0:
        raise RuntimeError(f"{method} {path} failed: code={payload.get('code')} msg={payload.get('msg')}")
    return payload.get("data") or {}


def all_pages(path, token):
    items = []
    page_token = ""
    while True:
        sep = "&" if "?" in path else "?"
        paged = f"{path}{sep}page_token={page_token}" if page_token else path
        data = request_json("GET", paged, token)
        items.extend(data.get("items") or [])
        if not data.get("has_more"):
            return items
        page_token = data.get("page_token") or ""


def field_by_name(fields, name):
    return next((f for f in fields if f.get("field_name") == name), None)


def fid(fields, name):
    f = field_by_name(fields, name)
    if not f:
        raise RuntimeError(f"missing field {name}")
    return f["field_id"]


def ensure_field(token, table_id, fields, field_name, field_type, property_=None):
    existing = field_by_name(fields, field_name)
    if existing:
        return existing
    body = {"field_name": field_name, "type": field_type}
    if property_:
        body["property"] = property_
    data = request_json("POST", f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields", token, body)
    field = data.get("field") or data
    fields.append(field)
    print(f"已新增字段：{field_name}")
    return field


def formula_prop(expression, formatter="", data_type=None):
    prop = {"formula_expression": expression, "formatter": formatter}
    if data_type == "number":
        prop["type"] = {"data_type": 2, "ui_type": "Number", "ui_property": {"formatter": formatter or "0.00"}}
    return prop


def try_ensure(label, fn, failures):
    try:
        return fn()
    except Exception as exc:
        failures.append({"field": label, "error": str(exc)})
        print(f"字段创建失败，已跳过：{label} -> {exc}")
        return None


def main():
    token_path = Path("data/secrets/feishu_tenant_access_token.txt")
    token = token_path.read_text(encoding="utf-8").strip()
    inbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/fields?page_size=100", token)
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100", token)
    order_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/fields?page_size=100", token)
    failures = []

    # Inbound batch fields.
    ensure_field(token, INBOUND, inbound_fields, "已出库数量", 2, {"formatter": "0"})
    out_qty_id = fid(inbound_fields, "已出库数量")
    in_qty_id = fid(inbound_fields, "入库数量")
    cost_id = fid(inbound_fields, "实际单件成本")
    std_name_id = fid(inbound_fields, "标准商品名称")
    in_date_id = fid(inbound_fields, "入库日期")
    remark_id = fid(inbound_fields, "批次备注")
    remaining = try_ensure(
        "剩余数量",
        lambda: ensure_field(
            token,
            INBOUND,
            inbound_fields,
            "剩余数量",
            20,
            formula_prop(
                f"bitable::$table[{INBOUND}].$field[{in_qty_id}]-bitable::$table[{INBOUND}].$field[{out_qty_id}]",
                "0",
                "number",
            ),
        ),
        failures,
    )
    if not remaining:
        ensure_field(token, INBOUND, inbound_fields, "剩余数量", 2, {"formatter": "0"})
    remaining_id = fid(inbound_fields, "剩余数量")
    try_ensure(
        "批次显示名",
        lambda: ensure_field(
            token,
            INBOUND,
            inbound_fields,
            "批次显示名",
            20,
            formula_prop(
                f"bitable::$table[{INBOUND}].$field[{std_name_id}]&\"｜\"&bitable::$table[{INBOUND}].$field[{in_date_id}]&\"｜成本\"&bitable::$table[{INBOUND}].$field[{cost_id}]&\"｜余\"&bitable::$table[{INBOUND}].$field[{remaining_id}]&\"｜\"&bitable::$table[{INBOUND}].$field[{remark_id}]"
            ),
        ),
        failures,
    )

    # Outbound fields based on selected batch.
    batch_id = fid(outbound_fields, "出库批次")
    out_count_id = fid(outbound_fields, "出库数量")
    out_old_sku_id = fid(outbound_fields, "货品编号")
    batch_cost = try_ensure(
        "批次实际单件成本",
        lambda: ensure_field(
            token,
            OUTBOUND,
            outbound_fields,
            "批次实际单件成本",
            20,
            formula_prop(f"bitable::$table[{OUTBOUND}].$field[{batch_id}].$column[{cost_id}]", "0.00", "number"),
        ),
        failures,
    )
    if not batch_cost:
        ensure_field(token, OUTBOUND, outbound_fields, "批次实际单件成本", 2, {"formatter": "0.00"})
    batch_cost_id = fid(outbound_fields, "批次实际单件成本")
    try_ensure(
        "批次剩余数量",
        lambda: ensure_field(
            token,
            OUTBOUND,
            outbound_fields,
            "批次剩余数量",
            20,
            formula_prop(f"bitable::$table[{OUTBOUND}].$field[{batch_id}].$column[{remaining_id}]", "0", "number"),
        ),
        failures,
    )
    batch_sku = try_ensure(
        "批次标准SKU",
        lambda: ensure_field(
            token,
            OUTBOUND,
            outbound_fields,
            "批次标准SKU",
            20,
            formula_prop(f"bitable::$table[{OUTBOUND}].$field[{batch_id}].$column[{fid(inbound_fields, '标准SKU')}]"),
        ),
        failures,
    )
    if not batch_sku:
        ensure_field(token, OUTBOUND, outbound_fields, "批次标准SKU", 1)
    batch_sku_id = fid(outbound_fields, "批次标准SKU")
    try_ensure(
        "出库成本",
        lambda: ensure_field(
            token,
            OUTBOUND,
            outbound_fields,
            "出库成本",
            20,
            formula_prop(
                f"bitable::$table[{OUTBOUND}].$field[{out_count_id}]*bitable::$table[{OUTBOUND}].$field[{batch_cost_id}]",
                "0.00",
                "number",
            ),
        ),
        failures,
    )
    try_ensure(
        "批次异常提示",
        lambda: ensure_field(
            token,
            OUTBOUND,
            outbound_fields,
            "批次异常提示",
            20,
            formula_prop(
                f"IF(ISBLANK(bitable::$table[{OUTBOUND}].$field[{batch_id}]),\"未选择出库批次\",IF(bitable::$table[{OUTBOUND}].$field[{out_count_id}]>bitable::$table[{OUTBOUND}].$field[{fid(outbound_fields, '批次剩余数量')}],\"出库数量超过批次剩余库存\",IF(bitable::$table[{OUTBOUND}].$field[{out_old_sku_id}]!=bitable::$table[{OUTBOUND}].$field[{batch_sku_id}],\"SKU与出库批次不一致\",\"正常\")))"
            ),
        ),
        failures,
    )

    # Order fields.
    other_fee = ensure_field(token, ORDER, order_fields, "其他费用", 2, {"formatter": "0.00"})
    order_cost = try_ensure(
        "订单总成本（批次）",
        lambda: ensure_field(
            token,
            ORDER,
            order_fields,
            "订单总成本（批次）",
            19,
            {
                "filter_info": {
                    "conditions": {
                        "children": [{"field_id": "fldUyCtwCE", "field_type": 20, "operator": "contains", "value": None}],
                        "conjunction": "and",
                    },
                    "target_table": OUTBOUND,
                },
                "formatter": "0.00",
                "formula": f"bitable::$table[{OUTBOUND}].FILTER(CurrentValue.$column[fldUyCtwCE].CONTAIN(bitable::$table[{ORDER}].$field[{fid(order_fields, '子订单编号')}])).$column[{fid(outbound_fields, '出库成本')}].LISTCOMBINE().SUM()",
                "roll_up": 1,
                "target_field": fid(outbound_fields, "出库成本"),
            },
        ),
        failures,
    )
    if not order_cost:
        ensure_field(token, ORDER, order_fields, "订单总成本（批次）", 2, {"formatter": "0.00"})
    try_ensure(
        "订单利润（批次）",
        lambda: ensure_field(
            token,
            ORDER,
            order_fields,
            "订单利润（批次）",
            20,
            formula_prop(
                f"bitable::$table[{ORDER}].$field[{fid(order_fields, '售价')}]-bitable::$table[{ORDER}].$field[{fid(order_fields, '订单总成本（批次）')}]-bitable::$table[{ORDER}].$field[{fid(order_fields, '运费')}]-bitable::$table[{ORDER}].$field[{fid(order_fields, '其他费用')}]",
                "0.00",
                "number",
            ),
        ),
        failures,
    )

    print(json.dumps({"failures": failures}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
