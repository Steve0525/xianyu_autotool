import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND = "tblVxO6jdNT9Q25Z"
OUTBOUND = "tblYdrsbDiXLrkhy"
TARGET_LINE = "O-02970"
OUT_DIR = Path("data/feishu_backups/specific_batch_trace")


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


def num(value):
    if value in (None, ""):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, list):
        if len(value) == 1:
            return num(value[0])
        return sum(num(item) for item in value)
    if isinstance(value, dict):
        for key in ("value", "number", "text"):
            if key in value:
                return num(value[key])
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


def main():
    inbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500")
    outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")

    target = None
    for record in outbound:
        fields = record.get("fields") or {}
        if text_value(fields.get("订单明细编号")) == TARGET_LINE:
            target = record
            break
    if not target:
        raise RuntimeError(f"Missing target line: {TARGET_LINE}")

    tf = target.get("fields") or {}
    sku_id = text_value(tf.get("出库标准SKU_ID"))
    current_batches = link_ids(tf.get("出库批次"))

    inbound_by_id = {}
    sku_batches = []
    for record in inbound:
        fields = record.get("fields") or {}
        batch_sku = link_ids(fields.get("标准SKU（数据清洗用）"))
        row = {
            "入库record_id": record["record_id"],
            "入库ID": text_value(fields.get("入库ID")),
            "标准商品名称": text_value(fields.get("标准商品名称")),
            "入库数量": num(fields.get("入库数量")),
            "实际单件成本": num(fields.get("实际单件成本")),
            "已出库数量": num(fields.get("【算】已出库数量")),
            "已锁定数量": num(fields.get("【算】已锁定数量")),
            "可售剩余数量": num(fields.get("【算】可售剩余数量")),
            "成本处理方式": text_value(fields.get("成本处理方式")),
            "批次备注": text_value(fields.get("批次备注")),
            "标准SKU_ID": batch_sku[0] if batch_sku else "",
        }
        inbound_by_id[record["record_id"]] = row
        if sku_id and row["标准SKU_ID"] == sku_id:
            sku_batches.append(row)

    usage_rows = []
    usage_by_batch = defaultdict(float)
    for record in outbound:
        fields = record.get("fields") or {}
        for batch_id in link_ids(fields.get("出库批次")):
            if batch_id not in {row["入库record_id"] for row in sku_batches}:
                continue
            qty = num(fields.get("【算】有效扣减数量")) + num(fields.get("【算】锁定数量"))
            usage_by_batch[batch_id] += qty
            usage_rows.append(
                {
                    "批次record_id": batch_id,
                    "入库ID": inbound_by_id.get(batch_id, {}).get("入库ID", ""),
                    "订单明细编号": text_value(fields.get("订单明细编号")),
                    "订单表": text_value(fields.get("订单表")),
                    "商品名称": text_value(fields.get("商品名称")) or text_value(fields.get("商品名称（手动）")),
                    "订单状态": text_value(fields.get("订单状态")),
                    "库存处理状态": text_value(fields.get("【填】库存处理状态")),
                    "出库数量": num(fields.get("出库数量")),
                    "有效扣减数量": num(fields.get("【算】有效扣减数量")),
                    "锁定数量": num(fields.get("【算】锁定数量")),
                    "计入占用数量": qty,
                }
            )

    for row in sku_batches:
        row["脚本统计占用"] = usage_by_batch[row["入库record_id"]]
        row["脚本统计剩余"] = row["入库数量"] - row["脚本统计占用"]
        row["是否当前出库批次"] = "是" if row["入库record_id"] in current_batches else ""

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    write_csv(OUT_DIR / f"{TARGET_LINE}_sku_batches.csv", sku_batches)
    write_csv(OUT_DIR / f"{TARGET_LINE}_batch_usage_rows.csv", usage_rows)

    result = {
        "target": {
            "record_id": target["record_id"],
            "订单明细编号": text_value(tf.get("订单明细编号")),
            "订单表": text_value(tf.get("订单表")),
            "商品名称": text_value(tf.get("商品名称")) or text_value(tf.get("商品名称（手动）")),
            "出库数量": num(tf.get("出库数量")),
            "订单状态": text_value(tf.get("订单状态")),
            "库存处理状态": text_value(tf.get("【填】库存处理状态")),
            "出库标准SKU_ID": sku_id,
            "当前出库批次": current_batches,
            "当前批次成本": num(tf.get("批次实际单件成本")),
            "最终出库成本": num(tf.get("最终出库成本")),
        },
        "current_batches": [inbound_by_id.get(batch_id, {"入库record_id": batch_id}) for batch_id in current_batches],
        "same_sku_batches": sorted(sku_batches, key=lambda row: (row["实际单件成本"], row["入库ID"])),
        "usage_csv": str(OUT_DIR / f"{TARGET_LINE}_batch_usage_rows.csv"),
        "batches_csv": str(OUT_DIR / f"{TARGET_LINE}_sku_batches.csv"),
    }
    result_path = OUT_DIR / f"{TARGET_LINE}_trace.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
