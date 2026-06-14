import csv
import json
import sys
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND = "tblYdrsbDiXLrkhy"
PROPOSAL_CSV = Path("data/feishu_backups/missing_outbound_batch_audit/rebalance_proposal/rebalance_proposals.csv")
BACKUP_CSV = Path("data/feishu_backups/missing_outbound_batch_audit/rebalance_proposal/rebalance_apply_backup.csv")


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


def batch_update(updates):
    for start in range(0, len(updates), 500):
        chunk = updates[start : start + 500]
        request_json("POST", f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records/batch_update", body={"records": chunk})
        print(f"Applied rebalance updates: {min(start + 500, len(updates))}/{len(updates)}")


def main():
    if not PROPOSAL_CSV.exists():
        raise RuntimeError(f"Missing proposal CSV: {PROPOSAL_CSV}")

    proposals = []
    with PROPOSAL_CSV.open(encoding="utf-8-sig") as fp:
        for row in csv.DictReader(fp):
            if row.get("是否变化") in {"新增", "改为其他批次"} and row.get("建议出库批次"):
                proposals.append(row)

    if not proposals:
        print(json.dumps({"updates": 0, "reason": "no changed proposals"}, ensure_ascii=False, indent=2))
        return

    outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    outbound_by_id = {record["record_id"]: record for record in outbound}

    backups = []
    updates = []
    missing = []
    for row in proposals:
        record = outbound_by_id.get(row["record_id"])
        if not record:
            missing.append(row["record_id"])
            continue
        fields = record.get("fields") or {}
        current_ids = link_ids(fields.get("出库批次"))
        backups.append(
            {
                "record_id": row["record_id"],
                "订单明细编号": text_value(fields.get("订单明细编号")),
                "商品名称": text_value(fields.get("商品名称")),
                "原出库批次record_id": " / ".join(current_ids),
                "建议出库批次record_id": row["建议出库批次"],
                "建议入库ID": row.get("建议入库ID", ""),
                "变化类型": row.get("是否变化", ""),
            }
        )
        updates.append({"record_id": row["record_id"], "fields": {"出库批次": [row["建议出库批次"]]}})

    write_csv(BACKUP_CSV, backups)
    batch_update(updates)

    print(
        json.dumps(
            {
                "proposal_changes": len(proposals),
                "updated": len(updates),
                "missing_records": missing,
                "backup_csv": str(BACKUP_CSV),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
