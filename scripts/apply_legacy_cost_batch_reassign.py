import csv
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND = "tblYdrsbDiXLrkhy"
CHANGES_CSV = Path(os.environ.get("LEGACY_REASSIGN_CHANGES_CSV", "data/feishu_backups/legacy_cost_batch_audit/reassign_proposal/legacy_cost_reassign_changes.csv"))
APPLY_DIR = Path(os.environ.get("LEGACY_REASSIGN_APPLY_DIR", "data/feishu_backups/legacy_cost_batch_audit/reassign_proposal/apply"))
BACKUP_CSV = APPLY_DIR / "legacy_cost_reassign_apply_backup.csv"
RESULT_JSON = APPLY_DIR / "legacy_cost_reassign_apply_result.json"

BATCH_FIELD = "出库批次"
COST_MODE_FIELD = "成本核算口径"
REMARK_FIELD = "【查】出库批次排查备注"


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


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as fp:
        return list(csv.DictReader(fp))


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row.keys()}) or ["empty"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def field_by_name(fields, name):
    return next((field for field in fields if field.get("field_name") == name), None)


def ensure_text_field(name):
    fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    existing = field_by_name(fields, name)
    if existing:
        return {"created": False, "field": existing}
    data = request_json(
        "POST",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields",
        body={"field_name": name, "type": 1},
    )
    return {"created": True, "field": data.get("field") or data}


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
        print(f"Updated legacy-cost batch reassignments: {done}/{len(updates)}")
        time.sleep(0.2)


def build_remark(row, current_batch):
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    return (
        f"{stamp} 按旧成本对账修正出库批次；"
        f"旧单位成本={row.get('旧单位成本', '')}；"
        f"原入库ID={row.get('当前入库ID', '')}；"
        f"原批次={current_batch or row.get('当前出库批次', '')}；"
        f"新入库ID={row.get('建议入库ID', '')}；"
        f"新批次={row.get('建议出库批次', '')}；"
        f"修正前差异={row.get('成本差异_当前减旧', '')}"
    )


def main():
    if not CHANGES_CSV.exists():
        raise RuntimeError(f"Missing changes CSV: {CHANGES_CSV}")

    changes = read_csv(CHANGES_CSV)
    changes = [row for row in changes if row.get("建议操作") == "改批次" and row.get("建议出库批次")]
    if not changes:
        print(json.dumps({"updated": 0, "reason": "no changes"}, ensure_ascii=False, indent=2))
        return

    remark_field_status = ensure_text_field(REMARK_FIELD)

    outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    outbound_by_id = {record["record_id"]: record for record in outbound}

    backups = []
    updates = []
    missing = []
    unchanged = []
    for row in changes:
        record_id = row["record_id"]
        record = outbound_by_id.get(record_id)
        if not record:
            missing.append(record_id)
            continue
        fields = record.get("fields") or {}
        current_batch_ids = link_ids(fields.get(BATCH_FIELD))
        current_batch = current_batch_ids[0] if current_batch_ids else ""
        target_batch = row["建议出库批次"]
        if current_batch == target_batch:
            unchanged.append(record_id)
            continue

        backups.append(
            {
                "record_id": record_id,
                "订单明细编号": text_value(fields.get("订单明细编号")),
                "商品名称": text_value(fields.get("商品名称")) or text_value(fields.get("商品名称（手动）")),
                "原出库批次": current_batch,
                "原批次文本": text_value(fields.get(BATCH_FIELD)),
                "原批次单件成本": number_value(fields.get("批次实际单件成本")),
                "原行实际成本": number_value(fields.get("【算】实际出库成本")),
                "建议出库批次": target_batch,
                "建议入库ID": row.get("建议入库ID", ""),
                "旧单位成本": row.get("旧单位成本", ""),
                "当前批次成本": row.get("当前批次成本", ""),
                "成本差异_当前减旧": row.get("成本差异_当前减旧", ""),
                "原排查备注": text_value(fields.get(REMARK_FIELD)),
            }
        )
        updates.append(
            {
                "record_id": record_id,
                "fields": {
                    BATCH_FIELD: [target_batch],
                    COST_MODE_FIELD: "批次成本",
                    REMARK_FIELD: build_remark(row, current_batch),
                },
            }
        )

    write_csv(BACKUP_CSV, backups)
    if updates:
        batch_update(updates)

    result = {
        "changes_csv": str(CHANGES_CSV),
        "backup_csv": str(BACKUP_CSV),
        "result_json": str(RESULT_JSON),
        "remark_field": REMARK_FIELD,
        "remark_field_created": remark_field_status["created"],
        "planned_changes": len(changes),
        "updated": len(updates),
        "missing_records": missing,
        "already_unchanged": len(unchanged),
    }
    RESULT_JSON.parent.mkdir(parents=True, exist_ok=True)
    RESULT_JSON.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
