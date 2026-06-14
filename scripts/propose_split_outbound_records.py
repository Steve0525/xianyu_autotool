import csv
import datetime as dt
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND = "tblVxO6jdNT9Q25Z"
OUTBOUND = "tblYdrsbDiXLrkhy"
ORDER = "tblLu9VwlHhUGuMq"
OUT_DIR = Path("data/feishu_backups/missing_outbound_batch_audit/split_proposal")

SKIP_INVENTORY_STATUS = {"已取消不扣库", "已退款取消", "无需扣库", "已退回入库"}
SKIP_ORDER_STATUS = {"收到订单"}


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


def add_lookup_option_maps(maps, fields):
    for field in fields:
        name = field.get("field_name")
        prop = field.get("property") or {}
        target_table = prop.get("target_table") or (prop.get("filter_info") or {}).get("target_table")
        target_field = prop.get("target_field")
        if not name or not target_table or not target_field:
            continue
        try:
            target_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{target_table}/fields?page_size=100")
        except Exception:
            continue
        source = next((item for item in target_fields if item.get("field_id") == target_field), None)
        if not source:
            continue
        source_maps = option_maps([source])
        if source_maps:
            maps[name] = next(iter(source_maps.values()))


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


def main():
    inbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/fields?page_size=100")
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    order_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/fields?page_size=100")
    inbound_maps = option_maps(inbound_fields)
    outbound_maps = option_maps(outbound_fields)
    order_maps = option_maps(order_fields)
    add_lookup_option_maps(inbound_maps, inbound_fields)
    add_lookup_option_maps(outbound_maps, outbound_fields)
    if "订单状态" in order_maps:
        outbound_maps["订单状态"] = order_maps["订单状态"]

    inbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500")
    outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")

    batches_by_sku = defaultdict(list)
    for record in inbound:
        fields = record.get("fields") or {}
        sku_id = first_link_id(fields.get("标准SKU（数据清洗用）")) or first_link_id(fields.get("标准SKU"))
        available = number_value(fields.get("【算】可售剩余数量"))
        if not sku_id or available <= 0:
            continue
        batch = {
            "record_id": record["record_id"],
            "入库ID": text_value(fields.get("入库ID")),
            "sku_id": sku_id,
            "标准商品名称": text_value(fields.get("标准商品名称")),
            "入库日期": date_value(fields.get("入库日期")),
            "available": available,
            "成本": number_value(fields.get("实际单件成本")),
            "成本处理方式": field_text(record, "成本处理方式", inbound_maps),
            "批次备注": text_value(fields.get("批次备注")),
        }
        batches_by_sku[sku_id].append(batch)

    for batches in batches_by_sku.values():
        # Large available batches first for large outbound rows.
        batches.sort(key=lambda item: (-item["available"], item["入库日期"], item["入库ID"], item["record_id"]))

    candidates = []
    skipped = []
    for record in outbound:
        fields = record.get("fields") or {}
        if link_ids(fields.get("出库批次")):
            continue
        qty = number_value(fields.get("出库数量"))
        sku_id = text_value(fields.get("出库标准SKU_ID"))
        order_status = field_text(record, "订单状态", outbound_maps)
        inventory_status = field_text(record, "【填】库存处理状态", outbound_maps)
        base = {
            "record_id": record["record_id"],
            "订单明细编号": text_value(fields.get("订单明细编号")),
            "订单编号": text_value(fields.get("订单编号")),
            "商品名称": text_value(fields.get("商品名称")),
            "出库日期": date_value(fields.get("出库日期")),
            "出库数量": qty,
            "出库标准SKU_ID": sku_id,
            "订单状态": order_status,
            "库存处理状态": inventory_status,
        }
        if order_status in SKIP_ORDER_STATUS:
            skipped.append({**base, "跳过原因": "订单状态为收到订单"})
            continue
        if inventory_status in SKIP_INVENTORY_STATUS:
            skipped.append({**base, "跳过原因": "库存处理状态无需扣库"})
            continue
        if not sku_id or qty <= 0:
            skipped.append({**base, "跳过原因": "缺少SKU或数量无效"})
            continue
        candidates.append(base)

    candidates.sort(key=lambda row: (-row["出库数量"], row["出库日期"], row["订单明细编号"], row["record_id"]))

    split_rows = []
    summary_rows = []
    unmatched = []
    for row in candidates:
        sku_id = row["出库标准SKU_ID"]
        needed = row["出库数量"]
        batches = [batch for batch in batches_by_sku.get(sku_id, []) if batch["available"] > 0]
        total_available = sum(batch["available"] for batch in batches)
        if total_available < needed:
            unmatched.append(
                {
                    **row,
                    "原因": "同SKU总可售不足，无法完整拆分",
                    "同SKU总可售": total_available,
                    "同SKU批次数": len(batches),
                    "候选入库ID": " / ".join(batch["入库ID"] for batch in batches[:10]),
                    "候选可售": " / ".join(str(batch["available"]) for batch in batches[:10]),
                }
            )
            continue

        original_needed = needed
        parts = []
        for batch in batches:
            if needed <= 0:
                break
            take = min(needed, batch["available"])
            if take <= 0:
                continue
            batch["available"] -= take
            needed -= take
            parts.append((batch, take))

        if needed > 0:
            unmatched.append({**row, "原因": "模拟分配失败，剩余未满足", "未满足数量": needed})
            continue

        summary_rows.append(
            {
                **row,
                "拆分条数": len(parts),
                "拆分后数量": " / ".join(str(part_qty) for _, part_qty in parts),
                "匹配入库ID": " / ".join(batch["入库ID"] for batch, _ in parts),
                "匹配成本": " / ".join(str(batch["成本"]) for batch, _ in parts),
                "是否需要新增记录": "是" if len(parts) > 1 else "否",
            }
        )
        for index, (batch, part_qty) in enumerate(parts, start=1):
            split_rows.append(
                {
                    **row,
                    "原出库数量": original_needed,
                    "拆分序号": index,
                    "拆分数量": part_qty,
                    "匹配入库record_id": batch["record_id"],
                    "匹配入库ID": batch["入库ID"],
                    "匹配批次可售分配前": batch["available"] + part_qty,
                    "匹配批次分配后剩余": batch["available"],
                    "匹配批次成本": batch["成本"],
                    "匹配成本处理方式": batch["成本处理方式"],
                    "匹配批次备注": batch["批次备注"],
                    "操作": "更新原记录" if index == 1 else "新增拆分记录",
                }
            )

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    write_csv(OUT_DIR / "split_summary.csv", summary_rows)
    write_csv(OUT_DIR / "split_rows.csv", split_rows)
    write_csv(OUT_DIR / "split_unmatched.csv", unmatched)
    write_csv(OUT_DIR / "split_skipped.csv", skipped)

    counts = Counter(row["拆分条数"] for row in summary_rows)
    result = {
        "candidate_records": len(candidates),
        "skipped_records": len(skipped),
        "splittable_records": len(summary_rows),
        "split_rows_total": len(split_rows),
        "new_records_needed": sum(max(0, int(row["拆分条数"]) - 1) for row in summary_rows),
        "unmatched_records": len(unmatched),
        "split_count_distribution": dict(sorted(counts.items())),
        "summary_csv": str(OUT_DIR / "split_summary.csv"),
        "split_rows_csv": str(OUT_DIR / "split_rows.csv"),
        "unmatched_csv": str(OUT_DIR / "split_unmatched.csv"),
        "skipped_csv": str(OUT_DIR / "split_skipped.csv"),
        "sample": summary_rows[:20],
    }
    (OUT_DIR / "split_summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
