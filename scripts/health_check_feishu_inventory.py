import csv
import datetime as dt
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
TABLES = {
    "purchase": ("采购记录", "tblK0TfcMIFvA9s9"),
    "inbound": ("库存入库管理", "tblVxO6jdNT9Q25Z"),
    "outbound": ("库存出库管理_1", "tblYdrsbDiXLrkhy"),
    "sku": ("货品库存台账", "tblEuHjWUyEMAlmP"),
    "order": ("订单表 _1", "tblLu9VwlHhUGuMq"),
}

HISTORICAL_DONE_STATUSES = {"确认签收", "已发货", "部分发货", "自留", "订单取消"}
FREE_MARKERS = ("免费", "白嫖")
TEMP_MARKERS = ("摩多摩多",)


def safe_name(name):
    return re.sub(r"[\\/:*?\"<>|]+", "_", name)


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({k for row in rows for k in row.keys()}) or ["record_id"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def text_value(value):
    if value is None:
        return ""
    if isinstance(value, list):
        return " ".join(text_value(v) for v in value).strip()
    if isinstance(value, dict):
        for key in ("text", "name", "value", "number"):
            if key in value:
                return text_value(value[key])
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value).strip()


def num(value):
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, list) and value:
        return num(value[0])
    if isinstance(value, dict):
        for key in ("value", "text", "number"):
            if key in value:
                return num(value[key])
    text = text_value(value).replace(",", "").replace("¥", "").replace("￥", "").strip()
    try:
        return float(text)
    except ValueError:
        return None


def link_ids(value):
    ids = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                ids.extend(item.get("record_ids") or [])
    elif isinstance(value, dict):
        ids.extend(value.get("record_ids") or [])
    return ids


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
        source = next((f for f in target_fields if f.get("field_id") == target_field or f.get("field_name") == target_field), None)
        if not source:
            continue
        source_maps = option_maps([source])
        if source_maps:
            maps[name] = next(iter(source_maps.values()))


def field_text(record, field_name, maps):
    raw = (record.get("fields") or {}).get(field_name)
    fmap = maps.get(field_name) or {}
    if isinstance(raw, list):
        return " ".join(field_text({"fields": {field_name: v}}, field_name, maps) for v in raw).strip()
    text = text_value(raw)
    return fmap.get(text, fmap.get(text.lower(), text)).strip()


def date_value(value):
    if value is None or value == "":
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


def normalize_name(name):
    s = text_value(name)
    s = re.sub(r"[（(](免费|白嫖|摩多摩多)[）)]", "", s)
    s = s.replace("免费", "").replace("白嫖", "")
    s = re.sub(r"(?<!\d)[123]$", "", s.strip())
    return re.sub(r"\s+", "", s).lower()


def load_context():
    fields = {}
    records = {}
    maps = {}
    for key, (_, table_id) in TABLES.items():
        fields[key] = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields?page_size=100")
        records[key] = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/records?page_size=500")
        maps[key] = option_maps(fields[key])
        add_lookup_option_maps(maps[key], fields[key])
    return fields, records, maps


def formula_text(field):
    prop = field.get("property") or {}
    return prop.get("formula_expression") or prop.get("formula") or ""


def analyze_field_dependencies(fields):
    deps = []
    sku_table_id = TABLES["sku"][1]
    inbound_table_id = TABLES["inbound"][1]
    outbound_table_id = TABLES["outbound"][1]
    sku_price_keywords = ("成本单价", "货品单价", "价格", "库存进货总价", "库存总价值")
    for table_key, table_fields in fields.items():
        table_name, table_id = TABLES[table_key]
        for field in table_fields:
            name = field.get("field_name")
            ftype = field.get("type")
            prop = field.get("property") or {}
            formula = formula_text(field)
            target_table = prop.get("target_table") or (prop.get("filter_info") or {}).get("target_table")
            target_field = prop.get("target_field")
            row = {
                "table": table_name,
                "field": name,
                "type": ftype,
                "ui_type": field.get("ui_type"),
                "target_table": target_table or "",
                "target_field": target_field or "",
                "formula": formula,
                "references_sku_table": bool((target_table == sku_table_id) or (sku_table_id in formula)),
                "references_inbound_actual_cost": "实际单件成本" in formula or ("fld2bGpkHN" in formula),
                "references_inbound_table": bool((target_table == inbound_table_id) or (inbound_table_id in formula)),
                "references_outbound_table": bool((target_table == outbound_table_id) or (outbound_table_id in formula)),
                "cost_field": any(k in name for k in ("成本", "单价", "价格", "总价")),
                "profit_field": any(k in name for k in ("利润", "毛利")),
                "remaining_field": any(k in name for k in ("剩余", "库存")),
                "possible_duplicate_calc": False,
                "possible_cycle_risk": False,
            }
            if row["references_sku_table"] and any(k in (name + formula) for k in sku_price_keywords):
                row["still_uses_sku_price"] = True
            else:
                row["still_uses_sku_price"] = False
            if "出库成本" in name or ("出库数量" in formula and "成本" in formula):
                row["calculates_outbound_cost"] = True
            else:
                row["calculates_outbound_cost"] = False
            if "利润" in name:
                row["calculates_order_profit"] = table_key == "order"
            else:
                row["calculates_order_profit"] = False
            deps.append(row)
    # Mark duplicate/cycle risks by names and table roles.
    cost_names = defaultdict(list)
    for row in deps:
        if row["cost_field"] or row["profit_field"] or row["remaining_field"]:
            cost_names[(row["table"], re.sub(r"[【】填算查旧 v2（）()]", "", row["field"]))].append(row["field"])
    for row in deps:
        if len(cost_names.get((row["table"], re.sub(r"[【】填算查旧 v2（）()]", "", row["field"])), [])) > 1:
            row["possible_duplicate_calc"] = True
        if row["references_inbound_table"] and row["references_outbound_table"]:
            row["possible_cycle_risk"] = True
    return deps


def check_sku(records, maps):
    sku_records = records["sku"]
    sku_maps = maps["sku"]
    status_counts = Counter()
    status_blank = []
    empty_name = []
    dup_groups = defaultdict(list)
    for r in sku_records:
        f = r.get("fields") or {}
        status = field_text(r, "SKU状态", sku_maps) or "空"
        status_counts[status] += 1
        name = field_text(r, "货品名称", sku_maps)
        activity = field_text(r, "活动/快闪店名称", sku_maps)
        role = field_text(r, "角色", sku_maps)
        ip = field_text(r, "所属IP", sku_maps)
        if status == "空":
            status_blank.append({"record_id": r["record_id"], "name": name, "activity": activity, "role": role, "ip": ip})
        if not name:
            empty_name.append({"record_id": r["record_id"], "activity": activity, "role": role, "ip": ip})
        dup_key = (normalize_name(name), activity, role, ip)
        dup_groups[dup_key].append({"record_id": r["record_id"], "name": name, "status": status})
    suspicious = []
    for key, items in dup_groups.items():
        names = sorted({i["name"] for i in items})
        active_items = [i for i in items if i["status"] != "已合并停用"]
        if len(names) > 1 or len(active_items) > 1:
            suspicious.append({"key": " | ".join(key), "count": len(items), "active_count": len(active_items), "names": " / ".join(names), "record_ids": ",".join(i["record_id"] for i in items)})
    # merged still used by new inbound/outbound
    merged_ids = {r["record_id"] for r in sku_records if field_text(r, "SKU状态", sku_maps) == "已合并停用"}
    inbound_uses = []
    for r in records["inbound"]:
        used = set(link_ids((r.get("fields") or {}).get("标准SKU"))) & merged_ids
        if used:
            inbound_uses.append({"record_id": r["record_id"], "merged_sku_ids": ",".join(used)})
    outbound_uses = []
    for r in records["outbound"]:
        out_sku_id = text_value((r.get("fields") or {}).get("出库标准SKU_ID"))
        batch_sku_id = text_value((r.get("fields") or {}).get("批次标准SKU_ID"))
        used = [x for x in (out_sku_id, batch_sku_id) if x in merged_ids]
        if used:
            outbound_uses.append({"record_id": r["record_id"], "merged_sku_ids": ",".join(used)})
    return {
        "status_counts": dict(status_counts),
        "status_blank": status_blank,
        "empty_name": empty_name,
        "suspicious_duplicates": suspicious,
        "merged_used_by_inbound": inbound_uses,
        "merged_used_by_outbound": outbound_uses,
    }


def check_inbound(records, maps):
    rows = defaultdict(list)
    for r in records["inbound"]:
        f = r.get("fields") or {}
        base = {
            "record_id": r["record_id"],
            "inbound_id": text_value(f.get("入库ID")),
            "raw_name": field_text(r, "货品名称_", maps["inbound"]) or field_text(r, "货品名称", maps["inbound"]),
            "standard_name": field_text(r, "标准商品名称", maps["inbound"]),
            "sku_ids": ",".join(link_ids(f.get("标准SKU"))),
            "qty": text_value(f.get("入库数量")),
            "actual_cost": text_value(f.get("实际单件成本")),
            "remaining": text_value(f.get("剩余数量")),
            "cost_method": field_text(r, "成本处理方式", maps["inbound"]),
            "batch_note": text_value(f.get("批次备注")),
        }
        qty = num(f.get("入库数量"))
        cost = num(f.get("实际单件成本"))
        remaining = num(f.get("剩余数量"))
        raw = base["raw_name"]
        if not link_ids(f.get("标准SKU")):
            rows["missing_standard_sku"].append(base)
        if cost is None:
            rows["missing_actual_cost"].append(base)
        if qty is None or qty <= 0:
            rows["invalid_qty"].append(base)
        if remaining is not None and remaining < 0:
            rows["negative_remaining"].append(base)
        if not base["cost_method"]:
            rows["missing_cost_method"].append(base)
        if any(m in raw for m in FREE_MARKERS) and base["cost_method"] != "满赠0成本":
            rows["free_wrong_cost_method"].append(base)
        has_temp_suffix = any(m in raw for m in TEMP_MARKERS) or bool(re.search(r"(?<!\d)[123]$", raw.strip()))
        if has_temp_suffix and not base["batch_note"]:
            rows["temp_suffix_empty_note"].append(base)
    return rows


def check_outbound(records, maps):
    rows = defaultdict(list)
    for r in records["outbound"]:
        f = r.get("fields") or {}
        batch_ids = link_ids(f.get("出库批次"))
        base = {
            "record_id": r["record_id"],
            "order": text_value(f.get("订单编号")),
            "name": field_text(r, "商品名称", maps["outbound"]),
            "qty": text_value(f.get("出库数量")),
            "batch_ids": ",".join(batch_ids),
            "batch_remaining": text_value(f.get("批次剩余数量")),
            "out_cost": text_value(f.get("出库成本")),
            "final_cost": text_value(f.get("最终出库成本")),
            "cost_basis": field_text(r, "成本核算口径", maps["outbound"]),
            "alert": text_value(f.get("批次异常提示")),
            "sku_consistency": text_value(f.get("批次SKU一致性")),
            "order_status": field_text(r, "订单状态", maps["outbound"]),
        }
        qty = num(f.get("出库数量"))
        remaining = num(f.get("批次剩余数量"))
        out_cost = num(f.get("出库成本"))
        if not batch_ids:
            rows["missing_batch"].append(base)
            if base["cost_basis"] not in ("无需追溯", "旧成本") and base["order_status"] not in HISTORICAL_DONE_STATUSES:
                rows["missing_batch_not_historical_done"].append(base)
        if qty is None or qty <= 0:
            rows["invalid_qty"].append(base)
        if batch_ids and base["sku_consistency"] == "不一致":
            rows["sku_mismatch"].append(base)
        if batch_ids and remaining is not None and remaining < 0:
            rows["negative_batch_remaining"].append(base)
        if batch_ids and out_cost is None:
            rows["missing_out_cost"].append(base)
        if not base["cost_basis"]:
            rows["missing_cost_basis"].append(base)
    return rows


def check_orders(records, maps):
    rows = defaultdict(list)
    for r in records["order"]:
        f = r.get("fields") or {}
        status = field_text(r, "订单状态", maps["order"])
        cost_status = field_text(r, "成本状态", maps["order"])
        linked_out = link_ids(f.get("子订单编号"))
        base = {
            "record_id": r["record_id"],
            "order_no": text_value(f.get("订单编号")),
            "status": status,
            "cost_status": cost_status,
            "linked_outbound_count": len(linked_out),
            "order_cost": text_value(f.get("订单总成本（批次）")),
            "old_order_cost": text_value(f.get("订单成本")),
            "profit": text_value(f.get("订单利润（批次）")),
            "old_profit": text_value(f.get("毛利润")),
        }
        if status in ("确认签收", "已发货", "部分发货") and cost_status != "正常":
            rows["shipped_cost_status_not_normal"].append(base)
        if not linked_out and status in ("确认签收", "已发货", "部分发货"):
            rows["shipped_no_outbound"].append(base)
    return rows


def main():
    out_dir = Path("data/feishu_backups") / f"health_check_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"
    fields, records, maps = load_context()
    deps = analyze_field_dependencies(fields)
    sku = check_sku(records, maps)
    inbound = check_inbound(records, maps)
    outbound = check_outbound(records, maps)
    # Make order maps understand status options.
    orders = check_orders(records, maps)

    write_csv(out_dir / "field_dependencies.csv", deps)
    for name, rows in inbound.items():
        write_csv(out_dir / f"inbound_{safe_name(name)}.csv", rows)
    for name, rows in outbound.items():
        write_csv(out_dir / f"outbound_{safe_name(name)}.csv", rows)
    for name, rows in orders.items():
        write_csv(out_dir / f"orders_{safe_name(name)}.csv", rows)
    write_csv(out_dir / "sku_suspicious_duplicates.csv", sku["suspicious_duplicates"])
    write_csv(out_dir / "sku_status_blank.csv", sku["status_blank"])
    write_csv(out_dir / "sku_empty_name.csv", sku["empty_name"])
    write_csv(out_dir / "sku_merged_used_by_inbound.csv", sku["merged_used_by_inbound"])
    write_csv(out_dir / "sku_merged_used_by_outbound.csv", sku["merged_used_by_outbound"])

    summary = {
        "output_dir": str(out_dir),
        "sku": {
            "normal_count": sku["status_counts"].get("启用", 0) + sku["status_counts"].get("空", 0),
            "merged_disabled_count": sku["status_counts"].get("已合并停用", 0),
            "pending_count": sku["status_counts"].get("待确认", 0),
            "blank_status_count": len(sku["status_blank"]),
            "suspicious_duplicate_groups": len(sku["suspicious_duplicates"]),
            "merged_used_by_inbound": len(sku["merged_used_by_inbound"]),
            "merged_used_by_outbound": len(sku["merged_used_by_outbound"]),
        },
        "field_dependencies": {
            "still_uses_sku_price": sum(1 for r in deps if r["still_uses_sku_price"]),
            "references_inbound_actual_cost": sum(1 for r in deps if r["references_inbound_actual_cost"]),
            "calculates_outbound_cost": sum(1 for r in deps if r["calculates_outbound_cost"]),
            "calculates_order_profit": sum(1 for r in deps if r["calculates_order_profit"]),
            "remaining_fields": sum(1 for r in deps if r["remaining_field"]),
            "duplicate_calc_risks": sum(1 for r in deps if r["possible_duplicate_calc"]),
            "cycle_risks": sum(1 for r in deps if r["possible_cycle_risk"]),
        },
        "inbound": {name: len(rows) for name, rows in inbound.items()},
        "outbound": {name: len(rows) for name, rows in outbound.items()},
        "orders": {name: len(rows) for name, rows in orders.items()},
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
