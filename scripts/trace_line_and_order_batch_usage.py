import csv
import json
import os
from collections import defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND = "tblVxO6jdNT9Q25Z"
OUTBOUND = "tblYdrsbDiXLrkhy"
LINE_NO = os.environ.get("TRACE_LINE_NO", "O-04133")
ORDER_NO = os.environ.get("TRACE_ORDER_NO", "CO-03410")
OUT_DIR = Path(os.environ.get("TRACE_OUT_DIR", "data/feishu_backups/line_order_trace"))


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
    ids = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                ids.extend(item.get("record_ids") or [])
    elif isinstance(value, dict):
        ids.extend(value.get("record_ids") or [])
    return ids


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row.keys()}) or ["empty"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def first_order_no(fields):
    return text_value(fields.get("订单表"))


def occupancy_qty(fields):
    return number_value(fields.get("【算】有效扣减数量")) + number_value(fields.get("【算】锁定数量"))


def main():
    inbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500")
    outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")

    target = None
    for record in outbound:
        fields = record.get("fields") or {}
        if text_value(fields.get("订单明细编号")) == LINE_NO:
            target = record
            break
    if not target:
        raise RuntimeError(f"未找到出库明细: {LINE_NO}")

    tf = target.get("fields") or {}
    sku_id = text_value(tf.get("出库标准SKU_ID"))
    current_batches = link_ids(tf.get("出库批次"))

    inbound_by_id = {}
    same_sku_batches = []
    for record in inbound:
        fields = record.get("fields") or {}
        sku_ids = link_ids(fields.get("标准SKU（数据清洗用）")) or link_ids(fields.get("标准SKU"))
        batch = {
            "入库record_id": record["record_id"],
            "入库ID": text_value(fields.get("入库ID")),
            "标准SKU_ID": sku_ids[0] if sku_ids else "",
            "标准商品名称": text_value(fields.get("标准商品名称")),
            "入库数量": number_value(fields.get("入库数量")),
            "实际单件成本": number_value(fields.get("实际单件成本")),
            "已出库数量": number_value(fields.get("【算】已出库数量")),
            "已锁定数量": number_value(fields.get("【算】已锁定数量")),
            "可售剩余数量": number_value(fields.get("【算】可售剩余数量")),
            "批次备注": text_value(fields.get("批次备注")),
        }
        inbound_by_id[record["record_id"]] = batch
        if batch["标准SKU_ID"] == sku_id:
            same_sku_batches.append(batch)

    same_sku_batch_ids = {row["入库record_id"] for row in same_sku_batches}
    usage_rows = []
    usage_by_batch = defaultdict(float)
    for record in outbound:
        fields = record.get("fields") or {}
        for batch_id in link_ids(fields.get("出库批次")):
            if batch_id not in same_sku_batch_ids:
                continue
            qty = occupancy_qty(fields)
            usage_by_batch[batch_id] += qty
            usage_rows.append(
                {
                    "占用批次record_id": batch_id,
                    "占用入库ID": inbound_by_id.get(batch_id, {}).get("入库ID", ""),
                    "批次成本": inbound_by_id.get(batch_id, {}).get("实际单件成本", ""),
                    "订单明细编号": text_value(fields.get("订单明细编号")),
                    "订单编号": text_value(fields.get("订单表")),
                    "商品名称": text_value(fields.get("商品名称")) or text_value(fields.get("商品名称（手动）")),
                    "订单状态": text_value(fields.get("订单状态")),
                    "库存处理状态": text_value(fields.get("【填】库存处理状态")),
                    "出库数量": number_value(fields.get("出库数量")),
                    "有效扣减数量": number_value(fields.get("【算】有效扣减数量")),
                    "锁定数量": number_value(fields.get("【算】锁定数量")),
                    "计入占用数量": qty,
                }
            )

    for row in same_sku_batches:
        row["脚本统计占用"] = usage_by_batch[row["入库record_id"]]
        row["脚本统计剩余"] = row["入库数量"] - row["脚本统计占用"]
        row["是否当前出库批次"] = "是" if row["入库record_id"] in current_batches else ""

    order_rows = []
    similar_order_groups = defaultdict(list)
    for record in outbound:
        fields = record.get("fields") or {}
        order_no = text_value(fields.get("订单表"))
        batch_ids = link_ids(fields.get("出库批次"))
        row = {
            "record_id": record["record_id"],
            "订单编号": order_no,
            "订单明细编号": text_value(fields.get("订单明细编号")),
            "商品名称": text_value(fields.get("商品名称")) or text_value(fields.get("商品名称（手动）")),
            "订单状态": text_value(fields.get("订单状态")),
            "库存处理状态": text_value(fields.get("【填】库存处理状态")),
            "出库数量": number_value(fields.get("出库数量")),
            "出库批次": " / ".join(batch_ids),
            "批次成本": number_value(fields.get("批次实际单件成本")),
            "最终出库成本": number_value(fields.get("最终出库成本")),
            "排查备注": text_value(fields.get("【查】出库批次排查备注")),
        }
        if order_no == ORDER_NO:
            order_rows.append(row)
        if order_no:
            similar_order_groups[order_no].append(row)

    partial_orders = []
    for order_no, rows in similar_order_groups.items():
        if len(rows) <= 1:
            continue
        has_batch = any(row["出库批次"] for row in rows)
        no_batch = [row for row in rows if not row["出库批次"]]
        if not has_batch or not no_batch:
            continue
        # This focuses on active/pre-ship orders where partial batch allocation can confuse shortage reading.
        active_no_batch = [
            row for row in no_batch
            if row["库存处理状态"] not in {"已取消不扣库", "已退款取消", "无需扣库", "已退回入库"}
        ]
        if not active_no_batch:
            continue
        partial_orders.append(
            {
                "订单编号": order_no,
                "出库明细数": len(rows),
                "有批次明细数": sum(1 for row in rows if row["出库批次"]),
                "无批次明细数": len(no_batch),
                "无批次活跃明细": "；".join(f"{row['订单明细编号']} {row['商品名称']} x{row['出库数量']} 状态={row['库存处理状态']}" for row in active_no_batch[:6]),
            }
        )

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    write_csv(OUT_DIR / f"{LINE_NO}_same_sku_batches.csv", same_sku_batches)
    write_csv(OUT_DIR / f"{LINE_NO}_batch_usage_rows.csv", usage_rows)
    write_csv(OUT_DIR / f"{ORDER_NO}_order_rows.csv", order_rows)
    write_csv(OUT_DIR / "partial_batch_orders.csv", partial_orders)

    result = {
        "target": {
            "record_id": target["record_id"],
            "订单明细编号": text_value(tf.get("订单明细编号")),
            "订单编号": text_value(tf.get("订单表")),
            "商品名称": text_value(tf.get("商品名称")) or text_value(tf.get("商品名称（手动）")),
            "出库数量": number_value(tf.get("出库数量")),
            "订单状态": text_value(tf.get("订单状态")),
            "库存处理状态": text_value(tf.get("【填】库存处理状态")),
            "出库标准SKU_ID": sku_id,
            "当前出库批次": current_batches,
            "当前批次成本": number_value(tf.get("批次实际单件成本")),
            "最终出库成本": number_value(tf.get("最终出库成本")),
        },
        "same_sku_99_batches": [row for row in same_sku_batches if abs(row["实际单件成本"] - 99) < 0.0001],
        "same_sku_usage_rows_count": len(usage_rows),
        "order_rows_count": len(order_rows),
        "partial_orders_count": len(partial_orders),
        "files": {
            "batches": str(OUT_DIR / f"{LINE_NO}_same_sku_batches.csv"),
            "usage": str(OUT_DIR / f"{LINE_NO}_batch_usage_rows.csv"),
            "order": str(OUT_DIR / f"{ORDER_NO}_order_rows.csv"),
            "partial_orders": str(OUT_DIR / "partial_batch_orders.csv"),
        },
    }
    (OUT_DIR / f"{LINE_NO}_{ORDER_NO}_trace.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
