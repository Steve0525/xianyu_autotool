import csv
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
SKU_TABLE_ID = "tblEuHjWUyEMAlmP"
INBOUND_TABLE_ID = "tblVxO6jdNT9Q25Z"
OUTBOUND_TABLE_ID = "tblYdrsbDiXLrkhy"
ORDER_TABLE_ID = "tblLu9VwlHhUGuMq"
OUT_DIR = Path("data/feishu_backups/product_stock_trace")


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


def first_existing(fields, names):
    for name in names:
        if name in fields:
            return fields.get(name)
    return None


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row.keys()}) or ["empty"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2:
        raise SystemExit("Usage: python scripts/trace_one_standard_product_stock.py <标准商品名称>")
    target = sys.argv[1]

    sku_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE_ID}/records?page_size=500")
    inbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND_TABLE_ID}/records?page_size=500")
    outbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND_TABLE_ID}/records?page_size=500")
    order_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER_TABLE_ID}/records?page_size=500")
    orders_by_id = {record["record_id"]: record for record in order_records}

    sku_rows = []
    for record in sku_records:
        fields = record.get("fields") or {}
        if text_value(fields.get("货品名称")) == target:
            sku_rows.append(
                {
                    "record_id": record["record_id"],
                    "货品名称": text_value(fields.get("货品名称")),
                    "累积入库数量": number_value(fields.get("【算】累积入库数量（标准商品名称）")),
                    "需求占用数量": number_value(fields.get("需求占用数量")),
                    "剩余库存": number_value(fields.get("剩余库存")),
                    "库存总价值": number_value(fields.get("库存总价值")),
                    "库存进货总价": number_value(fields.get("库存进货总价")),
                }
            )

    inbound_rows = []
    batch_ids = set()
    for record in inbound_records:
        fields = record.get("fields") or {}
        if text_value(fields.get("标准商品名称")) != target:
            continue
        batch_ids.add(record["record_id"])
        inbound_rows.append(
            {
                "record_id": record["record_id"],
                "入库ID": text_value(fields.get("入库ID")),
                "原始商品名称": text_value(fields.get("商品名称")),
                "标准商品名称": text_value(fields.get("标准商品名称")),
                "入库日期": text_value(fields.get("入库日期")),
                "入库数量": number_value(fields.get("入库数量")),
                "已出库数量": number_value(fields.get("【算】已出库数量")),
                "已锁定数量": number_value(fields.get("【算】已锁定数量")),
                "可售剩余数量": number_value(fields.get("【算】可售剩余数量")),
                "实际单件成本": number_value(fields.get("实际单件成本")),
                "成本处理方式": text_value(fields.get("成本处理方式")),
                "批次备注": text_value(fields.get("批次备注")),
            }
        )

    outbound_rows = []
    status_summary = defaultdict(float)
    order_summary = defaultdict(float)
    for record in outbound_records:
        fields = record.get("fields") or {}
        name = text_value(fields.get("商品名称"))
        batch_name = text_value(fields.get("批次商品名称"))
        linked_batches = set(link_ids(fields.get("出库批次")))
        if name != target and batch_name != target and not (linked_batches & batch_ids):
            continue
        order_ids = link_ids(first_existing(fields, ("订单", "订单表", "关联订单")))
        order_fields = (orders_by_id.get(order_ids[0], {}).get("fields") or {}) if order_ids else {}
        status = text_value(fields.get("【填】库存处理状态")) or text_value(fields.get("库存处理状态"))
        order_no = text_value(first_existing(order_fields, ("订单编号", "订单ID", "订单号"))) or text_value(first_existing(fields, ("订单编号", "订单", "订单表")))
        order_status = text_value(first_existing(order_fields, ("订单状态", "状态"))) or text_value(first_existing(fields, ("订单状态", "状态")))
        qty = number_value(fields.get("出库数量"))
        locked = number_value(fields.get("【算】锁定数量"))
        deducted = number_value(fields.get("【算】有效扣减数量"))
        active = 0 if status in {"已取消不扣库", "已退款取消", "已退回入库", "无需扣库"} else qty
        status_summary[status] += qty
        order_summary[f"{order_status}|{status}"] += qty
        outbound_rows.append(
            {
                "record_id": record["record_id"],
                "订单编号": order_no,
                "客户名称": text_value(first_existing(order_fields, ("客户名称", "客户", "买家昵称"))) or text_value(first_existing(fields, ("客户名称", "客户", "买家昵称"))),
                "订单状态": order_status,
                "商品名称": name,
                "批次商品名称": batch_name,
                "出库数量": qty,
                "库存处理状态": status,
                "锁定数量": locked,
                "有效扣减数量": deducted,
                "按需求占用数量": active,
                "出库批次": " / ".join(linked_batches),
                "批次异常提示": text_value(fields.get("批次异常提示")) or text_value(fields.get("【查】批次异常提示")),
                "排查备注": text_value(fields.get("【查】出库批次排查备注")),
            }
        )

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe = "".join(ch if ch.isalnum() else "_" for ch in target)[:80]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    files = {
        "sku": OUT_DIR / f"{safe}_sku_{stamp}.csv",
        "inbound": OUT_DIR / f"{safe}_inbound_{stamp}.csv",
        "outbound": OUT_DIR / f"{safe}_outbound_{stamp}.csv",
        "summary": OUT_DIR / f"{safe}_summary_{stamp}.json",
    }
    write_csv(files["sku"], sku_rows)
    write_csv(files["inbound"], inbound_rows)
    write_csv(files["outbound"], outbound_rows)
    summary = {
        "target": target,
        "sku_rows": sku_rows,
        "inbound_totals": {
            "入库数量": sum(row["入库数量"] for row in inbound_rows),
            "已出库数量": sum(row["已出库数量"] for row in inbound_rows),
            "已锁定数量": sum(row["已锁定数量"] for row in inbound_rows),
            "可售剩余数量": sum(row["可售剩余数量"] for row in inbound_rows),
        },
        "outbound_totals": {
            "出库数量": sum(row["出库数量"] for row in outbound_rows),
            "锁定数量": sum(row["锁定数量"] for row in outbound_rows),
            "有效扣减数量": sum(row["有效扣减数量"] for row in outbound_rows),
            "按需求占用数量": sum(row["按需求占用数量"] for row in outbound_rows),
        },
        "by_inventory_status": dict(status_summary),
        "by_order_and_inventory_status": dict(order_summary),
        "inbound_rows": inbound_rows,
        "outbound_rows": outbound_rows,
        "files": {key: str(path) for key, path in files.items()},
    }
    files["summary"].write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
