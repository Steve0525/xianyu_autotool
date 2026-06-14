import argparse
import csv
import datetime as dt
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND = "tblVxO6jdNT9Q25Z"
OUTBOUND = "tblYdrsbDiXLrkhy"
AUDIT_CSV = Path("data/feishu_backups/missing_outbound_batch_audit/missing_outbound_batches_reasons.csv")
TARGET_REASON = "有可售批次但入库日期晚于出库日期，需确认是否允许跨日期匹配"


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


def first_link_id(value):
    ids = link_ids(value)
    return ids[0] if ids else ""


def date_value(value):
    if value in (None, ""):
        return ""
    if isinstance(value, list) and value:
        return date_value(value[0])
    raw = text_value(value)
    if raw.isdigit() and len(raw) == 13:
        return dt.datetime.fromtimestamp(int(raw) / 1000).strftime("%Y-%m-%d")
    if raw.isdigit() and len(raw) == 10:
        return dt.datetime.fromtimestamp(int(raw)).strftime("%Y-%m-%d")
    if re.match(r"^\d+(\.\d+)?E\+\d+$", raw, re.I):
        return dt.datetime.fromtimestamp(float(raw) / 1000).strftime("%Y-%m-%d")
    return raw[:10]


def option_maps(fields):
    maps = {}
    for field in fields:
        name = field.get("field_name")
        options = (field.get("property") or {}).get("options") or []
        if not name or not options:
            continue
        maps[name] = {option["id"]: option["name"] for option in options if option.get("id") and option.get("name")}
        maps[name].update({option["id"].lower(): option["name"] for option in options if option.get("id") and option.get("name")})
    return maps


def field_text(record, field_name, maps):
    raw = (record.get("fields") or {}).get(field_name)
    fmap = maps.get(field_name) or {}
    if isinstance(raw, list):
        return " ".join(field_text({"fields": {field_name: item}}, field_name, maps) for item in raw).strip()
    raw_text = text_value(raw)
    return fmap.get(raw_text, fmap.get(raw_text.lower(), raw_text)).strip()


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
        print(f"Updated date-late FIFO batches: {min(start + 500, len(updates))}/{len(updates)}")


def load_target_record_ids():
    if not AUDIT_CSV.exists():
        raise RuntimeError(f"Missing audit CSV: {AUDIT_CSV}")
    ids = set()
    with AUDIT_CSV.open(encoding="utf-8-sig") as fp:
        for row in csv.DictReader(fp):
            if row.get("原因") == TARGET_REASON:
                ids.add(row["record_id"])
    return ids


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    target_ids = load_target_record_ids()
    inbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/fields?page_size=100")
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    inbound_maps = option_maps(inbound_fields)
    outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    inbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500")

    batches_by_sku = defaultdict(list)
    for record in inbound:
        fields = record.get("fields") or {}
        sku_id = first_link_id(fields.get("标准SKU（数据清洗用）")) or first_link_id(fields.get("标准SKU"))
        available = number_value(fields.get("【算】可售剩余数量"))
        if not sku_id or available <= 0:
            continue
        batches_by_sku[sku_id].append(
            {
                "record_id": record["record_id"],
                "入库ID": text_value(fields.get("入库ID")),
                "入库日期": date_value(fields.get("入库日期")),
                "标准商品名称": text_value(fields.get("标准商品名称")),
                "available": available,
                "成本": number_value(fields.get("实际单件成本")),
                "成本处理方式": field_text(record, "成本处理方式", inbound_maps),
                "批次备注": text_value(fields.get("批次备注")),
            }
        )
    for batches in batches_by_sku.values():
        batches.sort(key=lambda item: (item["入库日期"], item["入库ID"], item["record_id"]))

    assignments = []
    skipped = []
    outbound_by_id = {record["record_id"]: record for record in outbound}
    records = [outbound_by_id[record_id] for record_id in target_ids if record_id in outbound_by_id]
    records.sort(key=lambda item: (date_value((item.get("fields") or {}).get("出库日期")), text_value((item.get("fields") or {}).get("订单明细编号")), item["record_id"]))

    for record in records:
        fields = record.get("fields") or {}
        base = {
            "record_id": record["record_id"],
            "订单明细编号": text_value(fields.get("订单明细编号")),
            "订单编号": text_value(fields.get("订单编号")),
            "商品名称": text_value(fields.get("商品名称")),
            "出库日期": date_value(fields.get("出库日期")),
            "出库数量": number_value(fields.get("出库数量")),
            "出库标准SKU_ID": text_value(fields.get("出库标准SKU_ID")),
        }
        if link_ids(fields.get("出库批次")):
            skipped.append({**base, "原因": "已有关联出库批次，跳过"})
            continue
        if not base["出库标准SKU_ID"] or base["出库数量"] <= 0:
            skipped.append({**base, "原因": "缺少SKU或数量无效"})
            continue
        candidates = [batch for batch in batches_by_sku.get(base["出库标准SKU_ID"], []) if batch["available"] >= base["出库数量"]]
        if not candidates:
            skipped.append({**base, "原因": "模拟扣减后没有足够可售批次"})
            continue
        selected = candidates[0]
        selected["available"] -= base["出库数量"]
        assignments.append(
            {
                **base,
                "匹配入库record_id": selected["record_id"],
                "匹配入库ID": selected["入库ID"],
                "匹配入库日期": selected["入库日期"],
                "匹配批次成本": selected["成本"],
                "匹配成本处理方式": selected["成本处理方式"],
                "匹配批次备注": selected["批次备注"],
                "规则": "忽略日期，同SKU FIFO，模拟扣减不超可售",
            }
        )

    out_dir = Path("data/feishu_backups/missing_outbound_batch_audit")
    assign_path = out_dir / "date_late_fifo_assignments.csv"
    skipped_path = out_dir / "date_late_fifo_skipped.csv"
    write_csv(assign_path, assignments)
    write_csv(skipped_path, skipped)

    if args.apply and assignments:
        updates = [
            {"record_id": row["record_id"], "fields": {"出库批次": [row["匹配入库record_id"]]}}
            for row in assignments
        ]
        batch_update(updates)

    print(
        json.dumps(
            {
                "apply": args.apply,
                "target_records": len(records),
                "assignments": len(assignments),
                "skipped": len(skipped),
                "assignments_csv": str(assign_path),
                "skipped_csv": str(skipped_path),
                "sample": assignments[:20],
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
