import json
import sys
from datetime import datetime
from pathlib import Path

from feishu_common import request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
SKU_TABLE_ID = "tblEuHjWUyEMAlmP"
INBOUND_TABLE_ID = "tblVxO6jdNT9Q25Z"
OUTBOUND_TABLE_ID = "tblYdrsbDiXLrkhy"
OUT_DIR = Path("data/feishu_backups/product_family_stock_diagnosis")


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


def search_records(table_id, field_name, keyword):
    body = {
        "filter": {
            "conjunction": "and",
            "conditions": [{"field_name": field_name, "operator": "contains", "value": [keyword]}],
        }
    }
    items = []
    page_token = ""
    while True:
        path = f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/records/search?page_size=500"
        if page_token:
            path += f"&page_token={page_token}"
        data = request_json("POST", path, body=body)
        items.extend(data.get("items") or [])
        if not data.get("has_more"):
            return items
        page_token = data.get("page_token") or ""


def compact_sku(record):
    fields = record.get("fields") or {}
    return {
        "record_id": record["record_id"],
        "货品名称": text_value(fields.get("货品名称")),
        "累积入库数量": number_value(fields.get("【算】累积入库数量（标准商品名称）")),
        "需求占用数量": number_value(fields.get("需求占用数量")),
        "剩余库存": number_value(fields.get("剩余库存")),
        "库存总价值": number_value(fields.get("库存总价值")),
    }


def compact_inbound(record):
    fields = record.get("fields") or {}
    return {
        "record_id": record["record_id"],
        "入库ID": text_value(fields.get("入库ID")),
        "标准商品名称": text_value(fields.get("标准商品名称")),
        "原商品名称": text_value(fields.get("货品名称_")),
        "入库数量": number_value(fields.get("入库数量")),
        "已出库数量": number_value(fields.get("【算】已出库数量")),
        "已锁定数量": number_value(fields.get("【算】已锁定数量")),
        "可售剩余数量": number_value(fields.get("【算】可售剩余数量")),
        "实际单件成本": number_value(fields.get("实际单件成本")),
        "可售库存成本": number_value(fields.get("【算】可售库存成本")),
        "批次备注": text_value(fields.get("批次备注")),
    }


def compact_outbound(record):
    fields = record.get("fields") or {}
    return {
        "record_id": record["record_id"],
        "订单明细编号": text_value(fields.get("订单明细编号")),
        "商品名称": text_value(fields.get("商品名称")),
        "订单状态": text_value(fields.get("订单状态")),
        "库存异常状态": text_value(fields.get("【填】库存异常状态")),
        "出库数量": number_value(fields.get("出库数量")),
        "锁定数量": number_value(fields.get("【算】锁定数量")),
        "有效扣减数量": number_value(fields.get("【算】有效扣减数量")),
        "出库批次": link_ids(fields.get("出库批次")),
        "批次商品名称": text_value(fields.get("批次商品名称")),
        "批次异常提示": text_value(fields.get("批次异常提示")),
    }


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2:
        raise SystemExit("Usage: python scripts/diagnose_product_family_stock.py <keyword>")
    keyword = sys.argv[1]
    target = sys.argv[2] if len(sys.argv) > 2 else keyword

    sku = [compact_sku(row) for row in search_records(SKU_TABLE_ID, "货品名称", keyword)]
    inbound = [compact_inbound(row) for row in search_records(INBOUND_TABLE_ID, "标准商品名称", keyword)]
    outbound = [compact_outbound(row) for row in search_records(OUTBOUND_TABLE_ID, "商品名称", keyword)]

    result = {
        "keyword": keyword,
        "target": target,
        "sku": sku,
        "inbound": inbound,
        "outbound": outbound,
        "target_summary": {
            "sku": [row for row in sku if row["货品名称"] == target],
            "inbound": [row for row in inbound if row["标准商品名称"] == target],
            "outbound": [row for row in outbound if row["商品名称"] == target],
        },
    }

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"diagnosis_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    result["file"] = str(path)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
