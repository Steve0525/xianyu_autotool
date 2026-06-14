import csv
import json
import sys
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND_TABLE_ID = "tblYdrsbDiXLrkhy"
OUT_DIR = Path("data/feishu_backups/outbound_name_mismatch_audit")
REMOVABLE_TOKENS = (
    "（免费）",
    "(免费)",
    "免费",
    "（白嫖）",
    "(白嫖)",
    "白嫖",
    "（摩多摩多）",
    "(摩多摩多)",
)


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


def normalize_removable_suffix(name):
    result = name
    removed = []
    for token in REMOVABLE_TOKENS:
        if token in result:
            result = result.replace(token, "")
            removed.append(token)
    return result.strip(), removed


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
    apply = "--apply" in sys.argv

    outbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND_TABLE_ID}/records?page_size=500")
    safe_updates = []
    uncertain = []
    all_mismatches = []

    for record in outbound_records:
        fields = record.get("fields") or {}
        product_name = text_value(fields.get("商品名称"))
        manual_name = text_value(fields.get("商品名称（手动）"))
        scan_name = text_value(fields.get("商品名称（扫码）"))
        batch_name = text_value(fields.get("批次商品名称"))
        if not batch_name:
            continue
        current_name = manual_name or product_name or scan_name
        if not current_name or current_name == batch_name:
            continue

        normalized, removed = normalize_removable_suffix(current_name)
        row = {
            "record_id": record["record_id"],
            "订单编号": text_value(fields.get("订单编号")) or text_value(fields.get("订单")),
            "客户名称": text_value(fields.get("客户名称")),
            "商品名称": product_name,
            "商品名称（手动）": manual_name,
            "商品名称（扫码）": scan_name,
            "批次商品名称": batch_name,
            "库存处理状态": text_value(fields.get("【填】库存处理状态")) or text_value(fields.get("库存处理状态")),
            "出库数量": text_value(fields.get("出库数量")),
            "移除标记": " / ".join(removed),
        }
        all_mismatches.append(row)
        if removed and normalized == batch_name:
            safe_updates.append(row)
        else:
            uncertain.append(row)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    files = {
        "all_mismatches": OUT_DIR / f"all_batch_name_mismatches_{stamp}.csv",
        "safe_updates": OUT_DIR / f"safe_suffix_updates_{stamp}.csv",
        "uncertain": OUT_DIR / f"uncertain_mismatches_{stamp}.csv",
        "backup": OUT_DIR / f"safe_suffix_updates_backup_{stamp}.json",
    }
    write_csv(files["all_mismatches"], all_mismatches)
    write_csv(files["safe_updates"], safe_updates)
    write_csv(files["uncertain"], uncertain)
    files["backup"].write_text(json.dumps({"safe_updates": safe_updates}, ensure_ascii=False, indent=2), encoding="utf-8")

    if apply and safe_updates:
        for start in range(0, len(safe_updates), 500):
            chunk = safe_updates[start : start + 500]
            request_json(
                "POST",
                f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND_TABLE_ID}/records/batch_update",
                body={
                    "records": [
                        {
                            "record_id": row["record_id"],
                            "fields": {"商品名称（手动）": row["批次商品名称"]},
                        }
                        for row in chunk
                    ]
                },
            )

    result = {
        "applied": apply,
        "all_mismatch_count": len(all_mismatches),
        "safe_suffix_update_count": len(safe_updates),
        "uncertain_mismatch_count": len(uncertain),
        "safe_update_samples": safe_updates[:30],
        "uncertain_samples": uncertain[:30],
        "files": {key: str(path) for key, path in files.items()},
    }
    result_path = OUT_DIR / f"result_{stamp}.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    result["files"]["result"] = str(result_path)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
