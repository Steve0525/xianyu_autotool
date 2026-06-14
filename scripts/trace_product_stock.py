import csv
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND = "tblVxO6jdNT9Q25Z"
OUTBOUND = "tblYdrsbDiXLrkhy"
ORDERS = "tblLu9VwlHhUGuMq"
SKU = "tblEuHjWUyEMAlmP"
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
        if len(value) == 1:
            return number_value(value[0])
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
    ids = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                ids.extend(item.get("record_ids") or [])
    elif isinstance(value, dict):
        ids.extend(value.get("record_ids") or [])
    return ids


def first_existing(fields, names):
    for name in names:
        if name in fields:
            return fields.get(name)
    return None


def all_text(fields):
    return " ".join(text_value(value) for value in fields.values())


def field_contains(fields, query):
    return query in all_text(fields)


def safe_name(value):
    return re.sub(r"[^0-9A-Za-z\u4e00-\u9fff._-]+", "_", value)[:80] or "trace"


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
        raise SystemExit("Usage: python scripts/trace_product_stock.py <商品名>")
    query = sys.argv[1]
    slug = safe_name(query)

    sku_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU}/records?page_size=500")
    inbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500")
    outbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    order_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDERS}/records?page_size=500")

    matching_skus = [record for record in sku_records if field_contains(record.get("fields") or {}, query)]
    sku_ids = {record["record_id"] for record in matching_skus}

    orders_by_id = {record["record_id"]: record for record in order_records}

    inbound_by_id = {}
    batches = []
    for record in inbound_records:
        fields = record.get("fields") or {}
        batch_sku_ids = []
        for name in ("标准SKU", "【填】标准SKU", "标准SKU（数据清洗用）"):
            batch_sku_ids.extend(link_ids(fields.get(name)))
        is_match = bool(sku_ids.intersection(batch_sku_ids)) or field_contains(fields, query)
        row = {
            "入库record_id": record["record_id"],
            "入库ID": text_value(first_existing(fields, ("入库ID", "编号"))),
            "标准商品名称": text_value(first_existing(fields, ("标准商品名称", "【填】标准商品名称", "商品名称"))),
            "标准SKU_record_id": " / ".join(batch_sku_ids),
            "入库数量": number_value(first_existing(fields, ("入库数量", "【填】入库数量"))),
            "已出库数量": number_value(first_existing(fields, ("【算】已出库数量", "已出库数量"))),
            "已锁定数量": number_value(first_existing(fields, ("【算】已锁定数量", "已锁定数量"))),
            "可售剩余数量": number_value(first_existing(fields, ("【算】可售剩余数量", "可售剩余数量"))),
            "剩余数量": number_value(first_existing(fields, ("【算】剩余数量", "剩余数量"))),
            "实际单件成本": number_value(first_existing(fields, ("【填】实际单件成本", "实际单件成本"))),
            "成本处理方式": text_value(first_existing(fields, ("成本处理方式", "【填】成本处理方式"))),
            "批次备注": text_value(first_existing(fields, ("【填】批次备注", "批次备注", "备注"))),
        }
        inbound_by_id[record["record_id"]] = row
        if is_match:
            batches.append(row)

    batch_ids = {row["入库record_id"] for row in batches}
    usage_by_batch = defaultdict(lambda: {"locked": 0.0, "deducted": 0.0})
    usage_rows = []
    target_outbound_rows = []

    for record in outbound_records:
        fields = record.get("fields") or {}
        linked_batches = []
        for name in ("出库批次", "【填】出库批次"):
            linked_batches.extend(link_ids(fields.get(name)))

        outbound_sku_ids = []
        for name in ("标准SKU", "【填】标准SKU"):
            outbound_sku_ids.extend(link_ids(fields.get(name)))
        outbound_sku_id_text = text_value(first_existing(fields, ("出库标准SKU_ID", "标准SKU_ID", "SKU_id")))
        is_target_sku = (
            bool(sku_ids.intersection(outbound_sku_ids))
            or any(sku_id and sku_id in outbound_sku_id_text for sku_id in sku_ids)
            or field_contains(fields, query)
            or any(batch_id in batch_ids for batch_id in linked_batches)
        )

        order_refs = []
        for name in ("订单表", "订单", "订单关联"):
            order_refs.extend(link_ids(fields.get(name)))
        order_fields = (orders_by_id.get(order_refs[0]) or {}).get("fields") if order_refs else {}

        qty = number_value(first_existing(fields, ("出库数量", "【填】出库数量", "数量")))
        locked = number_value(first_existing(fields, ("【算】锁定数量", "锁定数量")))
        deducted = number_value(first_existing(fields, ("【算】有效扣减数量", "有效扣减数量")))
        status = text_value(first_existing(fields, ("【填】库存处理状态", "库存处理状态")))
        if locked == 0 and status in {"预占库存", "已分拣"}:
            locked = qty
        if deducted == 0 and status in {"已发货扣库", "已完成"}:
            deducted = qty

        order_no = text_value(first_existing(fields, ("订单编号", "订单表", "订单")))
        customer = text_value(first_existing(fields, ("客户名称", "客户", "买家昵称")))
        if not customer:
            customer = text_value(first_existing(order_fields, ("客户名称", "客户", "买家昵称")))
        order_status = text_value(first_existing(fields, ("订单状态", "状态")))
        if not order_status:
            order_status = text_value(first_existing(order_fields, ("订单状态", "状态")))

        base_row = {
            "出库record_id": record["record_id"],
            "订单明细编号": text_value(first_existing(fields, ("订单明细编号", "出库明细编号", "编号"))),
            "订单编号": order_no,
            "客户名称": customer,
            "订单状态": order_status,
            "商品名称": text_value(first_existing(fields, ("商品名称", "商品名称（手动）", "标准商品名称"))),
            "出库数量": qty,
            "库存处理状态": status,
            "锁定数量": locked,
            "有效扣减数量": deducted,
            "占用数量": locked + deducted,
            "关联批次": " / ".join(linked_batches),
            "批次异常提示": text_value(first_existing(fields, ("【查】批次异常提示", "批次异常提示"))),
            "排查备注": text_value(first_existing(fields, ("【查】出库批次排查备注", "出库批次排查备注"))),
        }

        if is_target_sku:
            target_outbound_rows.append(base_row)

        for batch_id in linked_batches:
            if batch_id not in batch_ids:
                continue
            usage_by_batch[batch_id]["locked"] += locked
            usage_by_batch[batch_id]["deducted"] += deducted
            row = dict(base_row)
            row["占用入库record_id"] = batch_id
            row["占用入库ID"] = inbound_by_id.get(batch_id, {}).get("入库ID", "")
            usage_rows.append(row)

    for row in batches:
        usage = usage_by_batch[row["入库record_id"]]
        row["脚本统计锁定"] = usage["locked"]
        row["脚本统计已扣减"] = usage["deducted"]
        row["脚本统计总占用"] = usage["locked"] + usage["deducted"]
        row["脚本统计可售"] = row["入库数量"] - row["脚本统计总占用"]

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    batches_path = OUT_DIR / f"{slug}_batches.csv"
    usage_path = OUT_DIR / f"{slug}_usage_rows.csv"
    outbound_path = OUT_DIR / f"{slug}_all_outbound_rows.csv"
    result_path = OUT_DIR / f"{slug}_trace.json"

    write_csv(batches_path, batches)
    write_csv(usage_path, usage_rows)
    write_csv(outbound_path, target_outbound_rows)

    result = {
        "query": query,
        "matching_skus": [
            {
                "record_id": record["record_id"],
                "fields": {key: text_value(value) for key, value in (record.get("fields") or {}).items()},
            }
            for record in matching_skus
        ],
        "summary": {
            "sku_count": len(matching_skus),
            "batch_count": len(batches),
            "usage_count": len(usage_rows),
            "outbound_target_count": len(target_outbound_rows),
            "inbound_qty": sum(row["入库数量"] for row in batches),
            "locked_qty": sum(row["脚本统计锁定"] for row in batches),
            "deducted_qty": sum(row["脚本统计已扣减"] for row in batches),
            "available_qty": sum(row["脚本统计可售"] for row in batches),
        },
        "batches": batches,
        "usage_rows": usage_rows,
        "unbatched_target_outbound": [row for row in target_outbound_rows if not row["关联批次"]],
        "files": {
            "batches": str(batches_path),
            "usage": str(usage_path),
            "all_outbound": str(outbound_path),
            "trace": str(result_path),
        },
    }
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
