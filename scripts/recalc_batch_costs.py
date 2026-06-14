import json
import sys
import urllib.request
from collections import defaultdict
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


def ensure_field(token, table_id, field_name, field_type, property_=None):
    fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields?page_size=100", token)
    if any(f.get("field_name") == field_name for f in fields):
        return
    body = {"field_name": field_name, "type": field_type}
    if property_:
        body["property"] = property_
    request_json("POST", f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields", token, body)
    print(f"已新增字段：{field_name}")


def link_ids(value):
    ids = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                ids.extend(item.get("record_ids") or [])
    elif isinstance(value, dict):
        ids.extend(value.get("record_ids") or [])
    return ids


def num(value):
    if value is None or value == "":
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, list) and value:
        return num(value[0])
    if isinstance(value, dict):
        for key in ("value", "text"):
            if key in value:
                return num(value[key])
    try:
        return float(str(value).replace(",", "").replace("¥", "").replace("￥", "").strip())
    except ValueError:
        return 0.0


def batch_update(token, table_id, updates, label, chunk_size=500):
    for start in range(0, len(updates), chunk_size):
        chunk = updates[start : start + chunk_size]
        request_json(
            "POST",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/records/batch_update",
            token,
            {"records": chunk},
        )
        print(f"{label} {min(start + chunk_size, len(updates))}/{len(updates)}")


def main():
    token = Path("data/secrets/feishu_tenant_access_token.txt").read_text(encoding="utf-8").strip()
    ensure_field(
        token,
        ORDER,
        "成本状态",
        3,
        {"options": [{"name": "正常"}, {"name": "成本批次未完整关联"}]},
    )

    inbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500", token)
    outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500", token)
    orders = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/records?page_size=500", token)
    inbound_cost = {r["record_id"]: num((r.get("fields") or {}).get("实际单件成本")) for r in inbound}

    used_by_batch = defaultdict(float)
    order_cost = defaultdict(float)
    order_missing = defaultdict(int)
    outbound_missing_batch = 0
    outbound_overdraw = 0
    for out in outbound:
        f = out.get("fields") or {}
        qty = num(f.get("出库数量"))
        batch_ids = link_ids(f.get("出库批次"))
        order_ids = link_ids(f.get("订单表"))
        if not batch_ids:
            outbound_missing_batch += 1
            for oid in order_ids:
                order_missing[oid] += 1
            continue
        batch_id = batch_ids[0]
        used_by_batch[batch_id] += qty
        cost = qty * inbound_cost.get(batch_id, 0.0)
        for oid in order_ids:
            order_cost[oid] += cost

    inbound_updates = []
    for rec in inbound:
        rid = rec["record_id"]
        used = used_by_batch.get(rid, 0.0)
        current = num((rec.get("fields") or {}).get("已出库数量"))
        if abs(current - used) > 0.0001:
            inbound_updates.append({"record_id": rid, "fields": {"已出库数量": used}})

    order_updates = []
    for order in orders:
        oid = order["record_id"]
        status = "成本批次未完整关联" if order_missing.get(oid, 0) else "正常"
        cost = round(order_cost.get(oid, 0.0), 2)
        order_updates.append({"record_id": oid, "fields": {"订单总成本（批次）": cost, "成本状态": status}})

    print(json.dumps({
        "inbound_to_update": len(inbound_updates),
        "orders_to_update": len(order_updates),
        "outbound_missing_batch": outbound_missing_batch,
        "outbound_overdraw": outbound_overdraw,
    }, ensure_ascii=False, indent=2))
    if inbound_updates:
        batch_update(token, INBOUND, inbound_updates, "已更新入库已出库数量")
    if order_updates:
        batch_update(token, ORDER, order_updates, "已更新订单成本状态")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
