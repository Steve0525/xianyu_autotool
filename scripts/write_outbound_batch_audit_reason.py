import csv
import json
import sys
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND = "tblYdrsbDiXLrkhy"
AUDIT_CSV = Path("data/feishu_backups/missing_outbound_batch_audit/missing_outbound_batches_reasons.csv")
REASON_FIELD = "【查】出库批次排查备注"


def field_by_name(fields, name):
    return next((field for field in fields if field.get("field_name") == name), None)


def ensure_text_field(fields):
    field = field_by_name(fields, REASON_FIELD)
    if field:
        return field
    data = request_json(
        "POST",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields",
        body={"field_name": REASON_FIELD, "type": 1},
    )
    field = data.get("field") or data
    print(f"Created field: {REASON_FIELD}")
    return field


def reason_text(row):
    parts = [row.get("原因", "").strip()]
    details = []
    for label, key in [
        ("候选入库ID", "候选入库ID"),
        ("候选可售", "候选可售剩余"),
        ("候选剩余", "候选剩余"),
        ("候选成本", "候选成本"),
        ("放宽日期唯一", "放宽日期后是否唯一"),
        ("放宽日期候选", "放宽日期候选入库ID"),
    ]:
        value = (row.get(key) or "").strip()
        if value:
            details.append(f"{label}: {value}")
    if details:
        parts.append("；".join(details))
    return "\n".join(part for part in parts if part)[:5000]


def batch_update(updates):
    for start in range(0, len(updates), 500):
        chunk = updates[start : start + 500]
        request_json("POST", f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records/batch_update", body={"records": chunk})
        print(f"Updated audit reasons: {min(start + 500, len(updates))}/{len(updates)}")


def main():
    if not AUDIT_CSV.exists():
        raise RuntimeError(f"Missing audit CSV: {AUDIT_CSV}")

    fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    ensure_text_field(fields)

    updates = []
    with AUDIT_CSV.open(encoding="utf-8-sig") as fp:
        for row in csv.DictReader(fp):
            record_id = row.get("record_id")
            if not record_id:
                continue
            updates.append({"record_id": record_id, "fields": {REASON_FIELD: reason_text(row)}})

    if updates:
        batch_update(updates)

    print(json.dumps({"updated_records": len(updates), "field": REASON_FIELD}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
