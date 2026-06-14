import csv
import json
import sys
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND_TABLE_ID = "tblYdrsbDiXLrkhy"
OUT_DIR = Path("data/feishu_backups/outbound_name_mismatch_audit")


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

    outbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND_TABLE_ID}/records?page_size=500")
    updates = []
    for record in outbound_records:
        fields = record.get("fields") or {}
        product_name = text_value(fields.get("商品名称"))
        manual_name = text_value(fields.get("商品名称（手动）"))
        scan_name = text_value(fields.get("商品名称（扫码）"))
        batch_name = text_value(fields.get("批次商品名称"))
        current_name = manual_name or product_name or scan_name
        if not batch_name or not current_name or current_name == batch_name:
            continue
        updates.append(
            {
                "record_id": record["record_id"],
                "订单编号": text_value(fields.get("订单编号")) or text_value(fields.get("订单")),
                "客户名称": text_value(fields.get("客户名称")),
                "商品名称": product_name,
                "商品名称（手动）": manual_name,
                "商品名称（扫码）": scan_name,
                "批次商品名称": batch_name,
                "库存处理状态": text_value(fields.get("【填】库存处理状态")) or text_value(fields.get("库存处理状态")),
                "出库数量": text_value(fields.get("出库数量")),
            }
        )

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    backup_path = OUT_DIR / f"all_batch_name_updates_backup_{stamp}.json"
    csv_path = OUT_DIR / f"all_batch_name_updates_{stamp}.csv"
    result_path = OUT_DIR / f"all_batch_name_updates_result_{stamp}.json"
    backup_path.write_text(json.dumps({"updates": updates}, ensure_ascii=False, indent=2), encoding="utf-8")
    write_csv(csv_path, updates)

    for start in range(0, len(updates), 500):
        chunk = updates[start : start + 500]
        if not chunk:
            continue
        request_json(
            "POST",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND_TABLE_ID}/records/batch_update",
            body={
                "records": [
                    {"record_id": row["record_id"], "fields": {"商品名称（手动）": row["批次商品名称"]}}
                    for row in chunk
                ]
            },
        )

    result = {
        "updated_count": len(updates),
        "backup": str(backup_path),
        "csv": str(csv_path),
        "samples": updates[:30],
    }
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
