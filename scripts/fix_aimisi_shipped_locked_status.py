import json
import time
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND = "tblYdrsbDiXLrkhy"
OUT_DIR = Path("data/feishu_backups/status_fixes")
TARGET_LINES = ["O-08628", "O-08715"]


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
    by_line = {text_value((record.get("fields") or {}).get("订单明细编号")): record for record in records}
    targets = [by_line[line] for line in TARGET_LINES if line in by_line]
    missing = [line for line in TARGET_LINES if line not in by_line]
    if missing:
        raise RuntimeError(f"missing lines: {missing}")

    backup_path = OUT_DIR / f"aimisi_shipped_locked_backup_{stamp}.json"
    backup_path.write_text(json.dumps({"records": targets}, ensure_ascii=False, indent=2), encoding="utf-8")

    updates = []
    for record in targets:
        fields = record.get("fields") or {}
        line = text_value(fields.get("订单明细编号"))
        note = f"{readable} 状态修正：订单已发货，库存处理状态由已分拣改为已发货扣库，锁定数量转为有效扣减数量。"
        updates.append(
            {
                "record_id": record["record_id"],
                "fields": {
                    "【填】库存处理状态": "已发货扣库",
                    "【查】出库批次排查备注": append_note(text_value(fields.get("【查】出库批次排查备注")), note),
                },
            }
        )

    request_json(
        "POST",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records/batch_update",
        body={"records": updates},
    )
    time.sleep(1)
    result = {"backup": str(backup_path), "updated_lines": TARGET_LINES, "status": "已发货扣库"}
    result_path = OUT_DIR / f"aimisi_shipped_locked_result_{stamp}.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
