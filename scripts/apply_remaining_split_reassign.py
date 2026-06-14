import csv
import json
import os
import time
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND = "tblYdrsbDiXLrkhy"
SPLIT_CSV = Path(os.environ.get("LEGACY_SPLIT_REASSIGN_CSV", "data/feishu_backups/legacy_cost_batch_audit/rerun_20260526_after_manual_fix/remaining_mismatch_analysis/split_reassign_plan.csv"))
APPLY_DIR = Path(os.environ.get("LEGACY_SPLIT_REASSIGN_APPLY_DIR", "data/feishu_backups/legacy_cost_batch_audit/rerun_20260526_after_manual_fix/remaining_mismatch_analysis/apply"))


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


def clean_qty(value):
    qty = number_value(value)
    if abs(qty - round(qty)) < 1e-9:
        return int(round(qty))
    return qty


def main():
    split_rows = read_csv(SPLIT_CSV)
    if not split_rows:
        print(json.dumps({"updated": 0, "created": 0, "reason": "empty split plan"}, ensure_ascii=False, indent=2))
        return

    outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    outbound_by_id = {record["record_id"]: record for record in outbound}

    rows_by_record = {}
    for row in split_rows:
        rows_by_record.setdefault(row["record_id"], []).append(row)
    for rows in rows_by_record.values():
        rows.sort(key=lambda item: int(float(item["拆分序号"])))

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    backups = []
    updates = []
    creates = []
    create_plan = []
    missing = []

    for record_id, rows in rows_by_record.items():
        source = outbound_by_id.get(record_id)
        if not source:
            missing.append(record_id)
            continue
        fields = source.get("fields") or {}
        first = rows[0]
        current_batches = link_ids(fields.get("出库批次"))
        backups.append(
            {
                "record_id": record_id,
                "订单明细编号": text_value(fields.get("订单明细编号")),
                "商品名称": text_value(fields.get("商品名称")) or text_value(fields.get("商品名称（手动）")),
                "原出库数量": text_value(fields.get("出库数量")),
                "原出库批次": " / ".join(current_batches),
                "原成本核算口径": text_value(fields.get("成本核算口径")),
                "原排查备注": text_value(fields.get("【查】出库批次排查备注")),
                "新原记录数量": first["拆分数量"],
                "新原记录入库ID": first["建议入库ID"],
                "新原记录批次": first["建议出库批次"],
                "拆分后总条数": len(rows),
            }
        )
        updates.append(
            {
                "record_id": record_id,
                "fields": {
                    "出库数量": clean_qty(first["拆分数量"]),
                    "出库批次": [first["建议出库批次"]],
                    "成本核算口径": "批次成本",
                    "【查】出库批次排查备注": (
                        f"{stamp} 按旧成本核对拆分；原数量拆分后保留本行，"
                        f"匹配入库 {first['建议入库ID']}，旧单位成本 {first.get('旧单位成本', '')}"
                    ),
                },
            }
        )

        for row in rows[1:]:
            new_fields = {
                "出库数量": clean_qty(row["拆分数量"]),
                "出库批次": [row["建议出库批次"]],
                "出库标准SKU_ID": row["出库标准SKU_ID"],
                "商品名称（手动）": text_value(fields.get("商品名称（手动）")) or row["商品名称"],
                "成本核算口径": "批次成本",
                "【查】出库批次排查备注": (
                    f"{stamp} 由 {text_value(fields.get('订单明细编号')) or row['订单明细编号']} "
                    f"按旧成本核对拆分生成；匹配入库 {row['建议入库ID']}，旧单位成本 {row.get('旧单位成本', '')}"
                ),
                "父记录 2": [record_id],
            }
            order_ids = link_ids(fields.get("订单表"))
            if order_ids:
                new_fields["订单表"] = order_ids
            if fields.get("出库日期") not in (None, ""):
                new_fields["出库日期"] = fields.get("出库日期")
            if fields.get("【填】库存处理状态") not in (None, ""):
                new_fields["【填】库存处理状态"] = fields.get("【填】库存处理状态")
            creates.append({"fields": new_fields})
            create_plan.append(
                {
                    "source_record_id": record_id,
                    "source_order_line": text_value(fields.get("订单明细编号")) or row["订单明细编号"],
                    "商品名称": row["商品名称"],
                    "拆分数量": row["拆分数量"],
                    "建议入库ID": row["建议入库ID"],
                    "建议出库批次": row["建议出库批次"],
                }
            )

    APPLY_DIR.mkdir(parents=True, exist_ok=True)
    write_csv(APPLY_DIR / "remaining_split_backup.csv", backups)
    write_csv(APPLY_DIR / "remaining_split_create_plan.csv", create_plan)

    if updates:
        request_json("POST", f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records/batch_update", body={"records": updates})
        time.sleep(0.2)
    created = []
    if creates:
        data = request_json("POST", f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records/batch_create", body={"records": creates})
        created = data.get("records") or []

    result = {
        "source_records_updated": len(updates),
        "split_records_created": len(created),
        "created_record_ids": [record.get("record_id") for record in created],
        "missing_source_records": missing,
        "backup_csv": str(APPLY_DIR / "remaining_split_backup.csv"),
        "create_plan_csv": str(APPLY_DIR / "remaining_split_create_plan.csv"),
    }
    (APPLY_DIR / "remaining_split_apply_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
