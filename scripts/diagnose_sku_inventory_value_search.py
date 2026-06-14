import json
import sys
import time
from datetime import datetime
from pathlib import Path

from feishu_common import request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
SKU_TABLE_ID = "tblEuHjWUyEMAlmP"
INBOUND_TABLE_ID = "tblVxO6jdNT9Q25Z"
OUTBOUND_TABLE_ID = "tblYdrsbDiXLrkhy"
ORDER_TABLE_ID = "tblLu9VwlHhUGuMq"
OUT_DIR = Path("data/feishu_backups/sku_inventory_value_diagnosis")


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


def link_ids(value):
    if isinstance(value, dict):
        return value.get("record_ids") or []
    if isinstance(value, list):
        ids = []
        for item in value:
            ids.extend(link_ids(item))
        return ids
    return []


def search_records(table_id, field_name, value, field_names=None):
    body = {
        "filter": {
            "conjunction": "and",
            "conditions": [{"field_name": field_name, "operator": "is", "value": [value]}],
        }
    }
    if field_names:
        body["field_names"] = field_names
    items = []
    page_token = ""
    for _ in range(20):
        path = f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/records/search?page_size=500"
        if page_token:
            path += f"&page_token={page_token}"
        data = request_json("POST", path, body=body)
        items.extend(data.get("items") or [])
        if not data.get("has_more"):
            return items
        page_token = data.get("page_token") or ""
    return items


def get_record(table_id, record_id):
    for attempt in range(5):
        try:
            return request_json("GET", f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/records/{record_id}")["record"]
        except Exception as exc:
            if "1254607" not in str(exc) and "Data not ready" not in str(exc):
                raise
            time.sleep(3 + attempt)
    return request_json("GET", f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/records/{record_id}")["record"]


def first_existing(fields, names):
    for name in names:
        if name in fields:
            return fields.get(name)
    return None


def compact_sku(record):
    f = record.get("fields") or {}
    return {
        "record_id": record["record_id"],
        "货品名称": text_value(f.get("货品名称")),
        "官方售价": number_value(f.get("官方售价（元）")),
        "累积入库数量": number_value(f.get("【算】累积入库数量（标准商品名称）")),
        "需求占用数量": number_value(f.get("需求占用数量")),
        "剩余库存": number_value(f.get("剩余库存")),
        "库存总价值": number_value(f.get("库存总价值")),
        "库存进货总价": number_value(f.get("库存进货总价")),
    }


def compact_inbound(record):
    f = record.get("fields") or {}
    return {
        "record_id": record["record_id"],
        "入库ID": text_value(f.get("入库ID")),
        "入库数量": number_value(f.get("入库数量")),
        "已出库数量": number_value(f.get("【算】已出库数量")),
        "已锁定数量": number_value(f.get("【算】已锁定数量")),
        "可售剩余数量": number_value(f.get("【算】可售剩余数量")),
        "实际单件成本": number_value(f.get("实际单件成本")),
        "可售库存成本": number_value(f.get("【算】可售库存成本")),
        "成本处理方式": text_value(f.get("成本处理方式")),
        "备注": text_value(f.get("批次备注")),
    }


def compact_outbound(record):
    f = record.get("fields") or {}
    order_ids = link_ids(first_existing(f, ("订单", "订单表", "关联订单")))
    order_fields = {}
    if order_ids:
        try:
            order_fields = get_record(ORDER_TABLE_ID, order_ids[0]).get("fields") or {}
        except Exception:
            order_fields = {}
    return {
        "record_id": record["record_id"],
        "订单明细编号": text_value(first_existing(f, ("订单明细编号", "出库ID", "出库编号"))),
        "订单编号": text_value(first_existing(order_fields, ("订单编号", "订单ID", "订单号"))),
        "客户名称": text_value(first_existing(order_fields, ("客户名称", "客户", "买家昵称"))),
        "订单状态": text_value(first_existing(order_fields, ("订单状态", "状态"))) or text_value(f.get("订单状态")),
        "商品名称": text_value(f.get("商品名称")),
        "批次商品名称": text_value(f.get("批次商品名称")),
        "出库数量": number_value(f.get("出库数量")),
        "库存处理状态": text_value(first_existing(f, ("【填】库存处理状态", "库存处理状态"))),
        "锁定数量": number_value(f.get("【算】锁定数量")),
        "有效扣减数量": number_value(f.get("【算】有效扣减数量")),
        "出库批次": " / ".join(link_ids(f.get("出库批次"))),
        "批次实际单件成本": number_value(f.get("批次实际单件成本")),
        "预估出库成本": number_value(f.get("【算】预估出库成本")),
        "实际出库成本": number_value(f.get("【算】实际出库成本")),
    }


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2:
        raise SystemExit("Usage: python scripts/diagnose_sku_inventory_value_search.py <标准商品名称>")
    target = sys.argv[1]

    sku = [compact_sku(r) for r in search_records(SKU_TABLE_ID, "货品名称", target)]
    inbound_records = search_records(INBOUND_TABLE_ID, "标准商品名称", target)
    inbound = [compact_inbound(r) for r in inbound_records]
    outbound_records = search_records(OUTBOUND_TABLE_ID, "商品名称", target)
    batch_ids = {r["record_id"] for r in inbound_records}
    # Also include records found through linked batches if needed. We avoid full table scans here,
    # so this part is intentionally limited to direct product-name matches.
    outbound = [compact_outbound(r) for r in outbound_records]

    derived = {
        "批次入库数量合计": sum(row["入库数量"] for row in inbound),
        "批次已出库数量合计": sum(row["已出库数量"] for row in inbound),
        "批次已锁定数量合计": sum(row["已锁定数量"] for row in inbound),
        "批次可售剩余数量合计": sum(row["可售剩余数量"] for row in inbound),
        "批次可售库存成本合计": sum(row["可售库存成本"] for row in inbound),
        "出库数量合计": sum(row["出库数量"] for row in outbound),
        "出库锁定数量合计": sum(row["锁定数量"] for row in outbound),
        "出库有效扣减数量合计": sum(row["有效扣减数量"] for row in outbound),
        "未关联批次出库数量": sum(row["出库数量"] for row in outbound if not row["出库批次"]),
        "出库记录数": len(outbound),
        "入库批次数": len(inbound),
        "出库批次为空记录": [row for row in outbound if not row["出库批次"]],
    }
    result = {"target": target, "sku": sku, "derived": derived, "inbound": inbound, "outbound": outbound}
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"search_diagnosis_{stamp}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    result["file"] = str(path)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
