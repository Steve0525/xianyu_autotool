import json
import sys
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND_TABLE_ID = "tblYdrsbDiXLrkhy"
OUT_DIR = Path("data/feishu_backups/shiguang_stand_audit")
TARGET_KEYWORDS = ("2026四谎上海快闪",)
TARGET_TYPES = ("场景立牌", "亚克力摆件")
FREE_TOKENS = ("（免费）", "(免费)", "免费", "（白嫖）", "(白嫖)", "白嫖")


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


def normalize_free_suffix(name):
    result = name
    for token in FREE_TOKENS:
        result = result.replace(token, "")
    return result.strip()


def is_target_name(name):
    return all(keyword in name for keyword in TARGET_KEYWORDS) and any(kind in name for kind in TARGET_TYPES)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    outbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND_TABLE_ID}/records?page_size=500")
    candidates = []
    for record in outbound_records:
        fields = record.get("fields") or {}
        name = text_value(fields.get("商品名称"))
        manual_name = text_value(fields.get("商品名称（手动）"))
        batch_name = text_value(fields.get("批次商品名称"))
        if not batch_name:
            continue
        current_name = manual_name or name
        if not current_name:
            continue
        if not is_target_name(current_name) or not is_target_name(batch_name):
            continue
        if not any(token in current_name for token in FREE_TOKENS):
            continue
        if normalize_free_suffix(current_name) != batch_name:
            continue
        candidates.append(
            {
                "record_id": record["record_id"],
                "fields": {
                    "商品名称（手动）": batch_name,
                },
                "_before": {
                    "商品名称": name,
                    "商品名称（手动）": manual_name,
                    "批次商品名称": batch_name,
                },
            }
        )

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    backup_path = OUT_DIR / f"free_outbound_name_fix_backup_{stamp}.json"
    backup_path.write_text(json.dumps({"candidates": candidates}, ensure_ascii=False, indent=2), encoding="utf-8")

    for start in range(0, len(candidates), 500):
        chunk = candidates[start : start + 500]
        if not chunk:
            continue
        request_json(
            "POST",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND_TABLE_ID}/records/batch_update",
            body={"records": [{"record_id": row["record_id"], "fields": row["fields"]} for row in chunk]},
        )

    result = {
        "updated_count": len(candidates),
        "backup": str(backup_path),
        "updated_records": candidates,
    }
    result_path = OUT_DIR / f"free_outbound_name_fix_result_{stamp}.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
