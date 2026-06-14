import json
import time
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND = "tblYdrsbDiXLrkhy"
OUT_DIR = Path("data/feishu_backups/batch_priority_fixes")

RELEASE_LINE = "O-08540"
TARGET_LINE = "O-08715"
TARGET_BATCH_ID = "recvjKb4En9gTN"
TARGET_BATCH_NAME = "IN-07852"
OLD_TARGET_BATCH_NAME = "IN-07837"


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
    readable = datetime.now().strftime("%Y-%m-%d %H:%M")

    records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    by_line = {text_value((r.get("fields") or {}).get("订单明细编号")): r for r in records}
    release = by_line.get(RELEASE_LINE)
    target = by_line.get(TARGET_LINE)
    if not release or not target:
        raise RuntimeError(f"missing records: release={bool(release)} target={bool(target)}")

    backup = {
        "created_at": readable,
        "reason": "爱弥斯挂件套组批次优先级修正：收到订单不应占用具体批次，已分拣订单优先锁定现货。",
        "release_line": release,
        "target_line": target,
    }
    backup_path = OUT_DIR / f"aimisi_O08715_backup_{stamp}.json"
    backup_path.write_text(json.dumps(backup, ensure_ascii=False, indent=2), encoding="utf-8")

    release_fields = release.get("fields") or {}
    target_fields = target.get("fields") or {}

    release_note = (
        f"{readable} 批次优先级修正：本行仍为收到订单/未发货，不再占用具体批次；"
        f"释放 {TARGET_BATCH_NAME} 给已分拣订单 {TARGET_LINE}。"
    )
    target_note = (
        f"{readable} 批次优先级修正：本行已分拣，优先锁定现货；"
        f"从超额批次 {OLD_TARGET_BATCH_NAME} 改为 {TARGET_BATCH_NAME}，该批次由 {RELEASE_LINE} 释放。"
    )

    updates = [
        {
            "record_id": release["record_id"],
            "fields": {
                "出库批次": [],
                "【填】库存处理状态": "预占库存",
                "【查】出库批次排查备注": release_note,
                "【填】售后备注": append_note(text_value(release_fields.get("【填】售后备注")), release_note),
            },
        },
        {
            "record_id": target["record_id"],
            "fields": {
                "出库批次": [TARGET_BATCH_ID],
                "【填】库存处理状态": "已分拣",
                "成本核算口径": "批次成本",
                "【查】出库批次排查备注": target_note,
                "【填】售后备注": append_note(text_value(target_fields.get("【填】售后备注")), target_note),
            },
        },
    ]
    request_json(
        "POST",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records/batch_update",
        body={"records": updates},
    )
    time.sleep(1)

    result = {
        "backup": str(backup_path),
        "released_line": RELEASE_LINE,
        "target_line": TARGET_LINE,
        "target_batch": TARGET_BATCH_NAME,
    }
    result_path = OUT_DIR / f"aimisi_O08715_result_{stamp}.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
