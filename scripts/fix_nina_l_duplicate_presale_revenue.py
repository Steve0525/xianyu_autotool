import json
import time
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
ORDER = "tblLu9VwlHhUGuMq"
OUT_DIR = Path("data/feishu_backups/nina_l_duplicate_presale_fix")
TARGET_ORDER = "CO-03326"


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


def append_note(old_note, new_note):
    return f"{old_note}\n{new_note}" if old_note else new_note


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    readable_stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    orders = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/records?page_size=500")
    target = None
    for record in orders:
        if text_value((record.get("fields") or {}).get("订单编号")) == TARGET_ORDER:
            target = record
            break
    if not target:
        raise RuntimeError(f"Missing order: {TARGET_ORDER}")

    backup_path = OUT_DIR / f"revenue_backup_{stamp}.json"
    backup_path.write_text(json.dumps(target, ensure_ascii=False, indent=2), encoding="utf-8")

    fields = target.get("fields") or {}
    note = (
        f"{readable_stamp} 重复预售订单收入修正：后台确认未成交，"
        "实际成交保留在 O-08243；本订单 AI售价改为 0，避免利润重复计算。"
    )
    update = {
        "record_id": target["record_id"],
        "fields": {
            "AI售价": "0",
            "售后/排查备注": append_note(text_value(fields.get("售后/排查备注")), note),
        },
    }
    request_json(
        "POST",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/records/batch_update",
        body={"records": [update]},
    )
    time.sleep(1)
    result = {"backup": str(backup_path), "updated_order": TARGET_ORDER, "set_AI售价": "0"}
    result_path = OUT_DIR / f"revenue_result_{stamp}.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
