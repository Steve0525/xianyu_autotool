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

OUT_DIR = Path("data/feishu_backups/missing_outbound_batch_audit/rebalance_proposal")

HIGH_PRIORITY_ORDER_STATUS = {
    "确认签收",
    "已发货",
    "部分发货",
    "已分拣",
    "已打包",
    "已发视频",
}
LOW_PRIORITY_ORDER_STATUS = {
    "收到订单",
    "暂时不发",
    "预售",
    "缺货等待",
}
EXCLUDED_ORDER_STATUS = {"订单取消", "自留", "T恤缺货"}
EXCLUDED_INVENTORY_STATUS = {"已取消不扣库", "已退款取消", "无需扣库", "已退回入库"}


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


def priority_group(order_status, inventory_status):
    if order_status in EXCLUDED_ORDER_STATUS or inventory_status in EXCLUDED_INVENTORY_STATUS:
        return 99
    if order_status in HIGH_PRIORITY_ORDER_STATUS:
        return 1
    if inventory_status in {"已分拣", "已发货扣库", "已完成"}:
        return 1
    if order_status in LOW_PRIORITY_ORDER_STATUS or inventory_status in {"预占库存", "待确认"}:
        return 2
    return 3


def current_batch_id(record):
    return first_link_id((record.get("fields") or {}).get("出库批次"))


def main():
    inbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/fields?page_size=100")
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    inbound_maps = option_maps(inbound_fields)
    outbound_maps = option_maps(outbound_fields)
    add_lookup_option_maps(inbound_maps, inbound_fields)
    add_lookup_option_maps(outbound_maps, outbound_fields)

    inbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500")
    outbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")

    batches_by_sku = defaultdict(list)
    batch_meta = {}
    for record in inbound_records:
        fields = record.get("fields") or {}
        sku_id = first_link_id(fields.get("标准SKU（数据清洗用）")) or first_link_id(fields.get("标准SKU"))
        qty = number_value(fields.get("入库数量"))
        if not sku_id or qty <= 0:
            continue
        batch = {
            "record_id": record["record_id"],
            "入库ID": text_value(fields.get("入库ID")),
            "sku_id": sku_id,
            "标准商品名称": text_value(fields.get("标准商品名称")),
            "入库日期": date_value(fields.get("入库日期")),
            "capacity": qty,
            "remaining": qty,
            "成本": number_value(fields.get("实际单件成本")),
            "成本处理方式": field_text(record, "成本处理方式", inbound_maps),
            "批次备注": text_value(fields.get("批次备注")),
        }
        batches_by_sku[sku_id].append(batch)
        batch_meta[record["record_id"]] = batch
    for batches in batches_by_sku.values():
        batches.sort(key=lambda item: (item["capacity"], item["入库日期"], item["入库ID"], item["record_id"]))

    target_rows = []
    excluded_rows = []
    for record in outbound_records:
        fields = record.get("fields") or {}
        order_status = field_text(record, "订单状态", outbound_maps)
        inventory_status = field_text(record, "【填】库存处理状态", outbound_maps)
        group = priority_group(order_status, inventory_status)
        qty = number_value(fields.get("出库数量"))
        sku_id = text_value(fields.get("出库标准SKU_ID"))
        row = {
            "record": record,
            "record_id": record["record_id"],
            "订单明细编号": text_value(fields.get("订单明细编号")),
            "订单编号": text_value(fields.get("订单编号")),
            "商品名称": text_value(fields.get("商品名称")),
            "出库日期": date_value(fields.get("出库日期")),
            "出库数量": qty,
            "出库标准SKU_ID": sku_id,
            "订单状态": order_status,
            "库存处理状态": inventory_status,
            "priority_group": group,
            "当前出库批次": current_batch_id(record),
        }
        if group == 99:
            excluded_rows.append({**row, "排除原因": "取消/自留/无需扣库/退回入库"})
        elif not sku_id or qty <= 0:
            excluded_rows.append({**row, "排除原因": "缺少SKU或数量无效"})
        else:
            target_rows.append(row)

    target_rows.sort(key=lambda row: (row["priority_group"], -row["出库数量"], row["出库日期"], row["订单明细编号"], row["record_id"]))

    proposals = []
    unmatched = []
    for row in target_rows:
        sku_id = row["出库标准SKU_ID"]
        qty = row["出库数量"]
        current_id = row["当前出库批次"]
        batches = batches_by_sku.get(sku_id) or []
        candidates = [batch for batch in batches if batch["remaining"] >= qty]
        if not candidates:
            total_remaining = sum(batch["remaining"] for batch in batches)
            max_remaining = max([batch["remaining"] for batch in batches] or [0])
            unmatched.append(
                {
                    **{key: value for key, value in row.items() if key != "record"},
                    "原因": "重排后无单批足量批次",
                    "同SKU剩余总量": total_remaining,
                    "同SKU最大单批剩余": max_remaining,
                    "候选批次数": len([batch for batch in batches if batch["remaining"] > 0]),
                    "候选入库ID": " / ".join(batch["入库ID"] for batch in batches if batch["remaining"] > 0)[:1000],
                }
            )
            continue

        # Large orders are processed first; best-fit then preserves larger batches for any equal/later large orders.
        current_candidate = next((batch for batch in candidates if batch["record_id"] == current_id), None)
        selected = current_candidate or min(candidates, key=lambda batch: (batch["remaining"] - qty, batch["capacity"], batch["入库日期"], batch["入库ID"]))
        selected["remaining"] -= qty
        current_batch = batch_meta.get(current_id)
        proposals.append(
            {
                **{key: value for key, value in row.items() if key != "record"},
                "建议出库批次": selected["record_id"],
                "建议入库ID": selected["入库ID"],
                "建议批次入库数量": selected["capacity"],
                "建议批次分配后剩余": selected["remaining"],
                "建议批次成本": selected["成本"],
                "建议批次备注": selected["批次备注"],
                "当前入库ID": current_batch["入库ID"] if current_batch else "",
                "是否变化": "不变" if current_id == selected["record_id"] else ("新增" if not current_id else "改为其他批次"),
            }
        )

    current_matched_target = sum(1 for row in target_rows if row["当前出库批次"])
    proposed_matched = len(proposals)
    change_counts = Counter(row["是否变化"] for row in proposals)
    unmatched_by_group = Counter(row["priority_group"] for row in unmatched)
    unmatched_reason = Counter(row["原因"] for row in unmatched)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    write_csv(OUT_DIR / "rebalance_proposals.csv", proposals)
    write_csv(OUT_DIR / "rebalance_unmatched.csv", unmatched)
    write_csv(OUT_DIR / "rebalance_excluded.csv", excluded_rows)

    summary = {
        "target_records": len(target_rows),
        "excluded_records": len(excluded_rows),
        "current_matched_target": current_matched_target,
        "current_unmatched_target": len(target_rows) - current_matched_target,
        "proposed_matched": proposed_matched,
        "proposed_unmatched": len(unmatched),
        "matched_delta": proposed_matched - current_matched_target,
        "change_counts": dict(change_counts),
        "unmatched_by_priority_group": dict(unmatched_by_group),
        "unmatched_reasons": dict(unmatched_reason),
        "proposals_csv": str(OUT_DIR / "rebalance_proposals.csv"),
        "unmatched_csv": str(OUT_DIR / "rebalance_unmatched.csv"),
        "excluded_csv": str(OUT_DIR / "rebalance_excluded.csv"),
        "sample_changes": [row for row in proposals if row["是否变化"] != "不变"][:20],
    }
    (OUT_DIR / "rebalance_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
