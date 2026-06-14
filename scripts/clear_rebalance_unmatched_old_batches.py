import csv
import json
import sys
from pathlib import Path

from feishu_common import request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND = "tblYdrsbDiXLrkhy"
UNMATCHED_CSV = Path("data/feishu_backups/missing_outbound_batch_audit/rebalance_proposal/rebalance_unmatched.csv")
BACKUP_CSV = Path("data/feishu_backups/missing_outbound_batch_audit/rebalance_proposal/rebalance_clear_unmatched_backup.csv")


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
        print(f"Cleared unmatched old batches: {min(start + 500, len(updates))}/{len(updates)}")


def main():
    if not UNMATCHED_CSV.exists():
        raise RuntimeError(f"Missing unmatched CSV: {UNMATCHED_CSV}")
    rows = []
    updates = []
    with UNMATCHED_CSV.open(encoding="utf-8-sig") as fp:
        for row in csv.DictReader(fp):
            old_batch = (row.get("当前出库批次") or "").strip()
            if not old_batch:
                continue
            rows.append(
                {
                    "record_id": row["record_id"],
                    "订单明细编号": row.get("订单明细编号", ""),
                    "商品名称": row.get("商品名称", ""),
                    "出库数量": row.get("出库数量", ""),
                    "原出库批次record_id": old_batch,
                    "原因": row.get("原因", ""),
                }
            )
            updates.append({"record_id": row["record_id"], "fields": {"出库批次": []}})

    write_csv(BACKUP_CSV, rows)
    if updates:
        batch_update(updates)
    print(json.dumps({"cleared": len(updates), "backup_csv": str(BACKUP_CSV)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
