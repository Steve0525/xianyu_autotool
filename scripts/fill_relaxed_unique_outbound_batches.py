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

ACTIVE_STATUSES = {"预占库存", "已分拣", "已发货扣库", "已完成"}
CANCEL_OR_NO_DEDUCT = {"已取消不扣库", "已退款取消", "无需扣库"}


def link_ids(value):
    ids = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                ids.extend(item.get("record_ids") or [])
    elif isinstance(value, dict):
        ids.extend(value.get("record_ids") or [])
    return ids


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


def first_link_id(value):
    ids = link_ids(value)
    return ids[0] if ids else ""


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
        print(f"Updated outbound batches: {min(start + 500, len(updates))}/{len(updates)}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    inbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/fields?page_size=100")
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    inbound_maps = option_maps(inbound_fields)
    outbound_maps = option_maps(outbound_fields)
    inbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500")
    outbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")

    batches_by_sku = defaultdict(list)
    for rec in inbound_records:
        fields = rec.get("fields") or {}
        sku_id = first_link_id(fields.get("标准SKU（数据清洗用）")) or first_link_id(fields.get("标准SKU"))
        if not sku_id:
            continue
        available = number_value(fields.get("【算】可售剩余数量"))
        if available <= 0:
            continue
        batches_by_sku[sku_id].append(
            {
                "record_id": rec["record_id"],
                "入库ID": text_value(fields.get("入库ID")),
                "标准商品名称": text_value(fields.get("标准商品名称")),
                "入库日期": date_value(fields.get("入库日期")),
                "available": available,
                "cost": number_value(fields.get("实际单件成本")),
                "cost_method": field_text(rec, "成本处理方式", inbound_maps),
                "remark": text_value(fields.get("批次备注")),
            }
        )

    for batches in batches_by_sku.values():
        batches.sort(key=lambda batch: (batch["入库日期"], batch["入库ID"], batch["record_id"]))

    assignments = []
    skipped = []
    for rec in sorted(outbound_records, key=lambda item: (date_value((item.get("fields") or {}).get("出库日期")), text_value((item.get("fields") or {}).get("订单明细编号")), item["record_id"])):
        fields = rec.get("fields") or {}
        if link_ids(fields.get("出库批次")):
            continue

        status = field_text(rec, "【填】库存处理状态", outbound_maps)
        qty = number_value(fields.get("出库数量"))
        sku_id = text_value(fields.get("出库标准SKU_ID"))
        base = {
            "record_id": rec["record_id"],
            "订单明细编号": text_value(fields.get("订单明细编号")),
            "订单编号": text_value(fields.get("订单编号")),
            "商品名称": text_value(fields.get("商品名称")),
            "出库日期": date_value(fields.get("出库日期")),
            "出库数量": qty,
            "库存处理状态": status,
            "出库标准SKU_ID": sku_id,
        }

        if status in CANCEL_OR_NO_DEDUCT:
            skipped.append({**base, "原因": "取消/退款/无需扣库，跳过"})
            continue
        if status not in ACTIVE_STATUSES:
            skipped.append({**base, "原因": "库存处理状态不是锁库/扣库状态，跳过"})
            continue
        if not sku_id:
            skipped.append({**base, "原因": "缺少出库标准SKU_ID"})
            continue
        if qty <= 0:
            skipped.append({**base, "原因": "出库数量为空或小于等于0"})
            continue

        candidates = [batch for batch in batches_by_sku.get(sku_id, []) if batch["available"] >= qty]
        if len(candidates) != 1:
            skipped.append({**base, "原因": f"候选批次数不是1个：{len(candidates)}"})
            continue

        selected = candidates[0]
        selected["available"] -= qty
        assignments.append(
            {
                **base,
                "匹配入库record_id": selected["record_id"],
                "匹配入库ID": selected["入库ID"],
                "匹配入库日期": selected["入库日期"],
                "匹配批次成本": selected["cost"],
                "匹配成本处理方式": selected["cost_method"],
                "匹配批次备注": selected["remark"],
            }
        )

    out_dir = Path("data/feishu_backups/missing_outbound_batch_audit")
    assign_path = out_dir / "relaxed_unique_assignments.csv"
    skipped_path = out_dir / "relaxed_unique_skipped.csv"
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
