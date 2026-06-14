import csv
import json
from pathlib import Path


REPORT_DIR = Path("data/feishu_backups")


def latest_report():
    reports = sorted(REPORT_DIR.glob("sku_migration_report_*.json"), key=lambda p: p.stat().st_mtime)
    if not reports:
        raise SystemExit("No sku_migration_report_*.json found.")
    return reports[-1]


def main():
    report_path = latest_report()
    report = json.loads(report_path.read_text(encoding="utf-8"))
    out_path = REPORT_DIR / f"{report_path.stem}_sku_review.csv"
    rows = report.get("suspicious_duplicate_sku_groups") or []

    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "group_id",
                "decision",
                "keep_record_id",
                "merge_record_ids",
                "reason",
                "standard_name",
                "activity",
                "role",
                "ip",
                "sku_count",
                "raw_names",
                "record_ids",
            ],
        )
        writer.writeheader()
        for idx, item in enumerate(rows, start=1):
            key = item.get("key") or []
            record_ids = item.get("record_ids") or []
            writer.writerow(
                {
                    "group_id": idx,
                    "decision": "",
                    "keep_record_id": record_ids[0] if record_ids else "",
                    "merge_record_ids": ",".join(record_ids[1:]),
                    "reason": "",
                    "standard_name": key[0] if len(key) > 0 else "",
                    "activity": key[1] if len(key) > 1 else "",
                    "role": key[2] if len(key) > 2 else "",
                    "ip": key[3] if len(key) > 3 else "",
                    "sku_count": item.get("sku_count", ""),
                    "raw_names": " / ".join(item.get("raw_names") or []),
                    "record_ids": ",".join(record_ids),
                }
            )
    print(out_path)


if __name__ == "__main__":
    main()
