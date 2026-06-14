import csv
import datetime as dt
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND = "tblVxO6jdNT9Q25Z"
OUTBOUND = "tblYdrsbDiXLrkhy"
ORDER = "tblLu9VwlHhUGuMq"
OUT_DIR = Path("data/feishu_backups/missing_outbound_batch_audit/global_split_rebalance")

HIGH_PRIORITY_ORDER_STATUS = {"确认签收", "已发货", "部分发货", "已分拣", "已打包", "已发视频"}
LOW_PRIORITY_ORDER_STATUS = {"暂时不发", "预售", "缺货等待"}
SKIP_ORDER_STATUS = {"收到订单", "订单取消", "自留", "T恤缺货"}
SKIP_INVENTORY_STATUS = {"已取消不扣库", "已退款取消", "无需扣库", "已退回入库"}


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


def priority_group(order_status, inventory_status):
    if order_status in SKIP_ORDER_STATUS or inventory_status in SKIP_INVENTORY_STATUS:
        return 99
    if order_status in HIGH_PRIORITY_ORDER_STATUS or inventory_status in {"已分拣", "已发货扣库", "已完成"}:
        return 1
    if order_status in LOW_PRIORITY_ORDER_STATUS or inventory_status in {"预占库存", "待确认"}:
        return 2
    return 3


def qty_to_units(qty):
    if abs(qty - round(qty)) < 1e-9:
        return int(round(qty))
    return None


def select_parts_min_count(batches, qty):
    """Choose batch parts that cover qty with the fewest split rows.

    Tie-breakers:
    1. exact cover over over-cover
    2. lower leftover
    3. larger first part
    """
    if qty <= 0:
        return []

    single = [batch for batch in batches if batch["remaining"] >= qty]
    if single:
        selected = min(single, key=lambda b: (b["remaining"] - qty, b["remaining"], b["入库日期"], b["入库ID"]))
        return [(selected, qty)]

    # Integer dynamic programming for exact/minimal cover. Most inventory quantities are integer counts.
    target = qty_to_units(qty)
    usable = [batch for batch in batches if batch["remaining"] > 0]
    if target is None or target > 500 or len(usable) > 80:
        return greedy_parts(usable, qty)

    capped = [(batch, min(qty_to_units(batch["remaining"]) or 0, target)) for batch in usable]
    capped = [(batch, cap) for batch, cap in capped if cap > 0]
    # Keep larger batches first to make equal-count solutions use large chunks.
    capped.sort(key=lambda item: (-item[1], item[0]["入库日期"], item[0]["入库ID"]))

    # dp[sum] = list of batch indexes producing that sum with minimal count.
    dp = {0: []}
    for index, (batch, cap) in enumerate(capped):
        current = dict(dp)
        for total, combo in current.items():
            new_total = min(target, total + cap)
            new_combo = combo + [index]
            old_combo = dp.get(new_total)
            if old_combo is None or len(new_combo) < len(old_combo):
                dp[new_total] = new_combo
            elif old_combo is not None and len(new_combo) == len(old_combo):
                old_largest = max(capped[i][1] for i in old_combo) if old_combo else 0
                new_largest = max(capped[i][1] for i in new_combo)
                if new_largest > old_largest:
                    dp[new_total] = new_combo

    if target not in dp:
        return []

    combo = dp[target]
    remaining = qty
    parts = []
    for index in combo:
        batch, _cap = capped[index]
        take = min(batch["remaining"], remaining)
        if take > 0:
            parts.append((batch, take))
            remaining -= take
        if remaining <= 0:
            break
    if remaining > 1e-9:
        return greedy_parts(usable, qty)
    return parts


def greedy_parts(batches, qty):
    remaining = qty
    parts = []
    for batch in sorted(batches, key=lambda b: (-b["remaining"], b["入库日期"], b["入库ID"])):
        if remaining <= 0:
            break
        take = min(batch["remaining"], remaining)
        if take > 0:
            parts.append((batch, take))
            remaining -= take
    if remaining > 1e-9:
        return []
    return parts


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

    for batches in batches_by_sku.values():
        batches.sort(key=lambda item: (-item["capacity"], item["入库日期"], item["入库ID"], item["record_id"]))

    demands = []
    skipped = []
    for record in outbound:
        fields = record.get("fields") or {}
        order_status = field_text(record, "订单状态", outbound_maps)
        inventory_status = field_text(record, "【填】库存处理状态", outbound_maps)
        group = priority_group(order_status, inventory_status)
        qty = number_value(fields.get("出库数量"))
        sku_id = text_value(fields.get("出库标准SKU_ID"))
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
            "当前出库批次": " / ".join(link_ids(fields.get("出库批次"))),
            "priority_group": group,
        }
        if group == 99:
            skipped.append({**base, "跳过原因": "订单/库存状态不参与扣库"})
        elif not sku_id or qty <= 0:
            skipped.append({**base, "跳过原因": "缺少SKU或数量无效"})
        else:
            demands.append(base)

    # Per SKU, large demands first. High priority group is still before lower priority.
    demands.sort(key=lambda row: (row["priority_group"], row["出库标准SKU_ID"], -row["出库数量"], row["出库日期"], row["订单明细编号"], row["record_id"]))

    summary_rows = []
    split_rows = []
    unmatched = []
    for row in demands:
        batches = [batch for batch in batches_by_sku.get(row["出库标准SKU_ID"], []) if batch["remaining"] > 0]
        total_remaining = sum(batch["remaining"] for batch in batches)
        if total_remaining + 1e-9 < row["出库数量"]:
            unmatched.append(
                {
                    **row,
                    "原因": "同SKU总库存不足",
                    "同SKU剩余总量": total_remaining,
                    "候选入库ID": " / ".join(batch["入库ID"] for batch in batches[:10]),
                    "候选剩余": " / ".join(str(batch["remaining"]) for batch in batches[:10]),
                }
            )
            continue

        parts = select_parts_min_count(batches, row["出库数量"])
        if not parts:
            unmatched.append(
                {
                    **row,
                    "原因": "无法组成拆分方案",
                    "同SKU剩余总量": total_remaining,
                    "候选入库ID": " / ".join(batch["入库ID"] for batch in batches[:10]),
                    "候选剩余": " / ".join(str(batch["remaining"]) for batch in batches[:10]),
                }
            )
            continue

        for batch, take in parts:
            batch["remaining"] -= take

        summary_rows.append(
            {
                **row,
                "拆分条数": len(parts),
                "拆分后数量": " / ".join(str(take) for _, take in parts),
                "匹配入库ID": " / ".join(batch["入库ID"] for batch, _ in parts),
                "匹配成本": " / ".join(str(batch["成本"]) for batch, _ in parts),
                "是否需要新增记录": "是" if len(parts) > 1 else "否",
            }
        )
        for index, (batch, take) in enumerate(parts, start=1):
            split_rows.append(
                {
                    **row,
                    "原出库数量": row["出库数量"],
                    "拆分序号": index,
                    "拆分数量": take,
                    "匹配入库record_id": batch["record_id"],
                    "匹配入库ID": batch["入库ID"],
                    "匹配批次入库数量": batch["capacity"],
                    "匹配批次成本": batch["成本"],
                    "匹配成本处理方式": batch["成本处理方式"],
                    "匹配批次备注": batch["批次备注"],
                    "操作": "更新原记录" if index == 1 else "新增拆分记录",
                }
            )

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    write_csv(OUT_DIR / "global_split_summary.csv", summary_rows)
    write_csv(OUT_DIR / "global_split_rows.csv", split_rows)
    write_csv(OUT_DIR / "global_split_unmatched.csv", unmatched)
    write_csv(OUT_DIR / "global_split_skipped.csv", skipped)

    split_counts = Counter(row["拆分条数"] for row in summary_rows)
    current_matched = sum(1 for row in demands if row["当前出库批次"])
    result = {
        "demands": len(demands),
        "skipped": len(skipped),
        "current_matched_demands": current_matched,
        "current_unmatched_demands": len(demands) - current_matched,
        "proposed_matched_demands": len(summary_rows),
        "proposed_unmatched_demands": len(unmatched),
        "split_rows_total": len(split_rows),
        "new_records_needed": sum(max(0, int(row["拆分条数"]) - 1) for row in summary_rows),
        "split_count_distribution": dict(sorted(split_counts.items())),
        "summary_csv": str(OUT_DIR / "global_split_summary.csv"),
        "split_rows_csv": str(OUT_DIR / "global_split_rows.csv"),
        "unmatched_csv": str(OUT_DIR / "global_split_unmatched.csv"),
        "skipped_csv": str(OUT_DIR / "global_split_skipped.csv"),
        "sample": summary_rows[:20],
    }
    (OUT_DIR / "global_split_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
