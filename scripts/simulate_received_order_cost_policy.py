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
SKU = "tblEuHjWUyEMAlmP"
OUT_DIR = Path("data/feishu_backups/flow_health_simulation/received_order_cost_policy")

DEDUCT_STATUSES = {"已发货扣库", "已完成"}
LOCK_STATUSES = {"预占库存", "已分拣"}
NO_STOCK_STATUSES = {"已取消不扣库", "已退款取消", "已退回入库", "无需扣库"}
HIGH_ORDER_STATUSES = {"已发货", "确认签收", "部分发货"}
MIDDLE_ORDER_STATUSES = {"已分拣", "已打包", "已发视频", "预售", "缺货等待", "暂时不发"}
RECEIVED_ORDER_STATUS = "收到订单"
SKIP_ORDER_STATUSES = {"订单取消", "自留", "T恤缺货"}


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
        if len(value) == 1:
            return number_value(value[0])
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
        mapping = {}
        for option in options:
            oid = option.get("id")
            oname = option.get("name")
            if oid and oname:
                mapping[oid] = oname
                mapping[oid.lower()] = oname
        if name and mapping:
            maps[name] = mapping
    return maps


def field_text(record, field_name, maps):
    raw = (record.get("fields") or {}).get(field_name)
    fmap = maps.get(field_name) or {}
    if isinstance(raw, list):
        return " ".join(field_text({"fields": {field_name: item}}, field_name, maps) for item in raw).strip()
    text = text_value(raw)
    return fmap.get(text, fmap.get(text.lower(), text)).strip()


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row.keys()}) or ["empty"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def pick_single_batch(batches, qty):
    candidates = [batch for batch in batches if batch["remaining"] >= qty]
    if not candidates:
        return None
    # Best fit: use the smallest sufficient leftover to avoid wasting large batches.
    return sorted(candidates, key=lambda b: (b["remaining"] - qty, -b["capacity"], b["入库ID"]))[0]


def priority_group(order_status, inventory_status):
    if order_status in SKIP_ORDER_STATUSES or inventory_status in NO_STOCK_STATUSES:
        return 99
    if inventory_status in DEDUCT_STATUSES or order_status in HIGH_ORDER_STATUSES:
        return 1
    if inventory_status in LOCK_STATUSES or order_status in MIDDLE_ORDER_STATUSES:
        return 2
    if order_status == RECEIVED_ORDER_STATUS:
        return 3
    return 4


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    inbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500")
    outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    sku = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU}/records?page_size=500")
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    order_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/fields?page_size=100")
    maps = option_maps(outbound_fields)
    order_maps = option_maps(order_fields)
    if "订单状态" in order_maps:
        maps["订单状态"] = order_maps["订单状态"]

    sku_price = {}
    sku_name = {}
    for record in sku:
        fields = record.get("fields") or {}
        sku_price[record["record_id"]] = number_value(fields.get("官方售价（元）"))
        sku_name[record["record_id"]] = text_value(fields.get("货品名称"))

    batches_by_sku = defaultdict(list)
    for record in inbound:
        fields = record.get("fields") or {}
        sku_ids = link_ids(fields.get("标准SKU（数据清洗用）"))
        if not sku_ids:
            continue
        qty = number_value(fields.get("入库数量"))
        if qty <= 0:
            continue
        batch = {
            "record_id": record["record_id"],
            "入库ID": text_value(fields.get("入库ID")),
            "sku_id": sku_ids[0],
            "capacity": qty,
            "remaining": qty,
            "cost": number_value(fields.get("实际单件成本")),
        }
        batches_by_sku[sku_ids[0]].append(batch)
    for batches in batches_by_sku.values():
        batches.sort(key=lambda item: (-item["capacity"], item["入库ID"]))

    demands = []
    skipped = []
    for record in outbound:
        fields = record.get("fields") or {}
        qty = number_value(fields.get("出库数量"))
        sku_id = text_value(fields.get("出库标准SKU_ID"))
        order_status = field_text(record, "订单状态", maps)
        inventory_status = field_text(record, "【填】库存处理状态", maps)
        group = priority_group(order_status, inventory_status)
        row = {
            "record_id": record["record_id"],
            "订单明细编号": text_value(fields.get("订单明细编号")),
            "商品名称": text_value(fields.get("商品名称")) or text_value(fields.get("商品名称（手动）"),
            ),
            "出库数量": qty,
            "出库日期": date_value(fields.get("出库日期")),
            "订单状态": order_status,
            "库存处理状态": inventory_status,
            "出库标准SKU_ID": sku_id,
            "当前出库批次": " / ".join(link_ids(fields.get("出库批次"))),
            "当前实际出库成本": number_value(fields.get("【算】实际出库成本")),
            "SKU基准采购价": sku_price.get(sku_id, 0.0),
            "priority_group": group,
        }
        if group == 99 or qty <= 0 or not sku_id:
            skipped.append({**row, "跳过原因": "不参与库存/缺少SKU或数量"})
        else:
            demands.append(row)

    demands.sort(key=lambda row: (row["priority_group"], row["出库标准SKU_ID"], -row["出库数量"], row["订单明细编号"], row["record_id"]))

    results = []
    for row in demands:
        batches = batches_by_sku.get(row["出库标准SKU_ID"], [])
        batch = pick_single_batch(batches, row["出库数量"])
        if batch:
            batch["remaining"] -= row["出库数量"]
            final_cost = row["出库数量"] * batch["cost"]
            cost_source = "批次实际成本"
            assigned_batch = batch["record_id"]
            assigned_inbound_id = batch["入库ID"]
        else:
            assigned_batch = ""
            assigned_inbound_id = ""
            if row["SKU基准采购价"] > 0:
                final_cost = row["出库数量"] * row["SKU基准采购价"]
                cost_source = "SKU基准采购价"
            else:
                final_cost = 0.0
                cost_source = "待补成本"
        results.append(
            {
                **row,
                "建议出库批次": assigned_batch,
                "建议入库ID": assigned_inbound_id,
                "建议最终出库成本": final_cost,
                "建议成本来源": cost_source,
                "建议是否预占/扣库": "是" if assigned_batch else "否",
            }
        )

    received_rows = [row for row in results if row["订单状态"] == RECEIVED_ORDER_STATUS]
    no_batch_with_sku_cost = [row for row in results if not row["建议出库批次"] and row["建议成本来源"] == "SKU基准采购价"]
    no_batch_no_cost = [row for row in results if not row["建议出库批次"] and row["建议成本来源"] == "待补成本"]
    would_clear_current_batch = [row for row in results if row["当前出库批次"] and not row["建议出库批次"]]
    received_would_clear = [row for row in would_clear_current_batch if row["订单状态"] == RECEIVED_ORDER_STATUS]

    write_csv(OUT_DIR / "policy_simulation_results.csv", results)
    write_csv(OUT_DIR / "received_order_results.csv", received_rows)
    write_csv(OUT_DIR / "no_batch_with_sku_cost.csv", no_batch_with_sku_cost)
    write_csv(OUT_DIR / "no_batch_no_cost.csv", no_batch_no_cost)
    write_csv(OUT_DIR / "would_clear_current_batch.csv", would_clear_current_batch)
    write_csv(OUT_DIR / "received_would_clear_current_batch.csv", received_would_clear)
    write_csv(OUT_DIR / "skipped.csv", skipped)

    summary = {
        "demands": len(demands),
        "skipped": len(skipped),
        "assigned_batch": sum(1 for row in results if row["建议出库批次"]),
        "no_batch_with_sku_cost": len(no_batch_with_sku_cost),
        "no_batch_no_cost": len(no_batch_no_cost),
        "received_total": len(received_rows),
        "received_assigned_batch": sum(1 for row in received_rows if row["建议出库批次"]),
        "received_no_batch_with_sku_cost": sum(1 for row in received_rows if not row["建议出库批次"] and row["建议成本来源"] == "SKU基准采购价"),
        "received_no_batch_no_cost": sum(1 for row in received_rows if not row["建议出库批次"] and row["建议成本来源"] == "待补成本"),
        "would_clear_current_batch": len(would_clear_current_batch),
        "received_would_clear_current_batch": len(received_would_clear),
        "cost_source_counts": dict(Counter(row["建议成本来源"] for row in results)),
        "out_dir": str(OUT_DIR),
    }
    (OUT_DIR / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
