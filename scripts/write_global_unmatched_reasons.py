import csv
import json
from pathlib import Path

from feishu_common import request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND = "tblYdrsbDiXLrkhy"
UNMATCHED_CSV = Path("data/feishu_backups/missing_outbound_batch_audit/global_split_rebalance/global_split_unmatched.csv")


def main():
    rows = list(csv.DictReader(UNMATCHED_CSV.open(encoding="utf-8-sig", newline="")))
    updates = []
    for row in rows:
        message = f"全量重排后仍未匹配：{row.get('原因', '')}"
        if row.get("同SKU剩余总量") not in (None, ""):
            message += f"；同SKU剩余总量 {row.get('同SKU剩余总量')}"
        if row.get("候选入库ID"):
            message += f"；候选入库 {row.get('候选入库ID')}；候选剩余 {row.get('候选剩余')}"
        updates.append(
            {
                "record_id": row["record_id"],
                "fields": {
                    "出库批次": [],
                    "成本核算口径": "待补批次",
                    "【查】出库批次排查备注": message,
                },
            }
        )

    for start in range(0, len(updates), 500):
        request_json(
            "POST",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records/batch_update",
            body={"records": updates[start : start + 500]},
        )

    print(json.dumps({"updated_unmatched_reason": len(updates)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
