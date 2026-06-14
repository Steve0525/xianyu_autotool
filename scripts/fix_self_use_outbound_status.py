import csv
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND = "tblYdrsbDiXLrkhy"
OUT_DIR = Path("data/feishu_backups/self_use_status_fix")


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


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row.keys()}) or ["empty"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def batch_update(updates):
    done = 0
    for start in range(0, len(updates), 500):
        chunk = updates[start : start + 500]
        request_json(
            "POST",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records/batch_update",
            body={"records": chunk},
        )
        done += len(chunk)
        print(f"Updated self-use statuses: {done}/{len(updates)}")
        time.sleep(0.2)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")

    backups = []
    updates = []
    for record in records:
        fields = record.get("fields") or {}
        order_status = text_value(fields.get("订单状态"))
        inventory_status = text_value(fields.get("【填】库存处理状态"))
        if order_status not in {"自留", "optsXnSHoi"} or inventory_status != "无需扣库":
            continue
        backups.append(
            {
                "record_id": record["record_id"],
                "订单明细编号": text_value(fields.get("订单明细编号")),
                "订单表": text_value(fields.get("订单表")),
                "商品名称": text_value(fields.get("商品名称")) or text_value(fields.get("商品名称（手动）")),
                "出库数量": text_value(fields.get("出库数量")),
                "订单状态": order_status,
                "原库存处理状态": inventory_status,
                "新库存处理状态": "已完成",
                "出库批次": text_value(fields.get("出库批次")),
                "最终出库成本": text_value(fields.get("最终出库成本")),
            }
        )
        updates.append({"record_id": record["record_id"], "fields": {"【填】库存处理状态": "已完成"}})

    backup_csv = OUT_DIR / f"self_use_need_stock_deduction_{stamp}.csv"
    write_csv(backup_csv, backups)
    if updates:
        batch_update(updates)

    result = {
        "backup_csv": str(backup_csv),
        "matched_records": len(backups),
        "updated_records": len(updates),
        "rule": "订单状态=自留 且 库存处理状态=无需扣库 -> 库存处理状态=已完成",
    }
    result_path = OUT_DIR / f"result_{stamp}.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
