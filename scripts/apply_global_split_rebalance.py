import csv
import json
import sys
import time
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND = "tblYdrsbDiXLrkhy"
OUT_DIR = Path("data/feishu_backups/missing_outbound_batch_audit/global_split_rebalance")
SPLIT_ROWS_CSV = OUT_DIR / "global_split_rows.csv"
UNMATCHED_CSV = OUT_DIR / "global_split_unmatched.csv"
APPLY_DIR = OUT_DIR / "apply"
UPDATE_BACKUP_CSV = APPLY_DIR / "global_split_update_backup.csv"
CREATE_PLAN_CSV = APPLY_DIR / "global_split_create_plan.csv"
APPLY_RESULT_JSON = APPLY_DIR / "global_split_apply_result.json"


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


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row.keys()}) or ["empty"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as fp:
        return list(csv.DictReader(fp))


def clean_qty(value):
    qty = number_value(value)
    if abs(qty - round(qty)) < 1e-9:
        return int(round(qty))
    return qty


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
        print(f"Updated outbound records: {done}/{len(updates)}")
        time.sleep(0.2)


def batch_create(records):
    created = []
    done = 0
    for start in range(0, len(records), 500):
        chunk = records[start : start + 500]
        data = request_json(
            "POST",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records/batch_create",
            body={"records": chunk},
        )
        created.extend(data.get("records") or [])
        done += len(chunk)
        print(f"Created split records: {done}/{len(records)}")
        time.sleep(0.2)
    return created


def build_create_fields(source_fields, split_row):
    order_ids = link_ids(source_fields.get("订单表"))
    fields = {
        "订单明细编号": f"{split_row['订单明细编号']}-拆{split_row['拆分序号']}",
        "出库数量": clean_qty(split_row["拆分数量"]),
        "出库批次": [split_row["匹配入库record_id"]],
        "出库标准SKU_ID": split_row["出库标准SKU_ID"],
        "商品名称（手动）": text_value(source_fields.get("商品名称（手动）")) or split_row["商品名称"],
        "成本核算口径": "批次成本",
        "【查】出库批次排查备注": f"由 {split_row['订单明细编号']} 拆分生成；匹配入库 {split_row['匹配入库ID']}",
    }
    if order_ids:
        fields["订单表"] = order_ids
    if source_fields.get("出库日期") not in (None, ""):
        fields["出库日期"] = source_fields.get("出库日期")
    if source_fields.get("【填】库存处理状态"):
        fields["【填】库存处理状态"] = source_fields.get("【填】库存处理状态")
    return fields


def main():
    if not SPLIT_ROWS_CSV.exists():
        raise RuntimeError(f"Missing split rows CSV: {SPLIT_ROWS_CSV}")

    split_rows = read_csv(SPLIT_ROWS_CSV)
    if not split_rows:
        print(json.dumps({"updated": 0, "created": 0, "reason": "empty split rows"}, ensure_ascii=False, indent=2))
        return

    outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    outbound_by_id = {record["record_id"]: record for record in outbound}

    rows_by_record = {}
    for row in split_rows:
        rows_by_record.setdefault(row["record_id"], []).append(row)
    for rows in rows_by_record.values():
        rows.sort(key=lambda item: int(item["拆分序号"]))

    unmatched_ids = set()
    if UNMATCHED_CSV.exists():
        unmatched_ids = {row["record_id"] for row in read_csv(UNMATCHED_CSV) if row.get("record_id")}

    backups = []
    updates = []
    creates = []
    create_plan = []
    missing_source_records = []

    for record_id, rows in rows_by_record.items():
        source = outbound_by_id.get(record_id)
        if not source:
            missing_source_records.append(record_id)
            continue
        source_fields = source.get("fields") or {}
        first = rows[0]
        current_batch = " / ".join(link_ids(source_fields.get("出库批次")))
        current_qty = text_value(source_fields.get("出库数量"))
        backups.append(
            {
                "record_id": record_id,
                "订单明细编号": text_value(source_fields.get("订单明细编号")),
                "商品名称": text_value(source_fields.get("商品名称")) or text_value(source_fields.get("商品名称（手动）")),
                "原出库数量": current_qty,
                "原出库批次": current_batch,
                "新原行数量": first["拆分数量"],
                "新原行批次": first["匹配入库record_id"],
                "新原行入库ID": first["匹配入库ID"],
                "拆分条数": len(rows),
            }
        )
        updates.append(
            {
                "record_id": record_id,
                "fields": {
                    "出库数量": clean_qty(first["拆分数量"]),
                    "出库批次": [first["匹配入库record_id"]],
                    "成本核算口径": "批次成本",
                    "【查】出库批次排查备注": f"全量重排已匹配；匹配入库 {first['匹配入库ID']}",
                },
            }
        )
        for row in rows[1:]:
            fields = build_create_fields(source_fields, row)
            creates.append({"fields": fields})
            create_plan.append(
                {
                    "source_record_id": record_id,
                    "source_order_line": row["订单明细编号"],
                    "new_order_line": fields["订单明细编号"],
                    "商品名称": row["商品名称"],
                    "拆分数量": row["拆分数量"],
                    "匹配入库ID": row["匹配入库ID"],
                    "匹配入库record_id": row["匹配入库record_id"],
                }
            )

    unmatched_updates = []
    for record_id in sorted(unmatched_ids):
        if record_id in rows_by_record:
            continue
        source = outbound_by_id.get(record_id)
        if not source:
            continue
        fields = source.get("fields") or {}
        current_batch_ids = link_ids(fields.get("出库批次"))
        if current_batch_ids:
            backups.append(
                {
                    "record_id": record_id,
                    "订单明细编号": text_value(fields.get("订单明细编号")),
                    "商品名称": text_value(fields.get("商品名称")) or text_value(fields.get("商品名称（手动）")),
                    "原出库数量": text_value(fields.get("出库数量")),
                    "原出库批次": " / ".join(current_batch_ids),
                    "新原行数量": text_value(fields.get("出库数量")),
                    "新原行批次": "",
                    "新原行入库ID": "",
                    "拆分条数": 0,
                }
            )
            unmatched_updates.append(
                {
                    "record_id": record_id,
                    "fields": {
                        "出库批次": [],
                        "成本核算口径": "待补批次",
                        "【查】出库批次排查备注": "全量重排后仍未找到可用入库批次，已清空旧批次，需人工核对",
                    },
                }
            )

    APPLY_DIR.mkdir(parents=True, exist_ok=True)
    write_csv(UPDATE_BACKUP_CSV, backups)
    write_csv(CREATE_PLAN_CSV, create_plan)

    batch_update(updates)
    if unmatched_updates:
        batch_update(unmatched_updates)
    created_records = batch_create(creates)

    result = {
        "source_records_updated": len(updates),
        "unmatched_records_cleared": len(unmatched_updates),
        "split_records_created": len(created_records),
        "create_records_planned": len(creates),
        "missing_source_records": missing_source_records,
        "backup_csv": str(UPDATE_BACKUP_CSV),
        "create_plan_csv": str(CREATE_PLAN_CSV),
        "created_record_ids": [record.get("record_id") or record.get("id") for record in created_records],
    }
    APPLY_RESULT_JSON.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
