import csv
import datetime as dt
import json
import re
from collections import defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
BACKUP_PATH = Path("data/feishu_backups/feishu_backup_20260521_012220.json")
OUT_DIR = Path("data/feishu_backups/profit_reconciliation")
ORDER_TABLE_ID = "tblLu9VwlHhUGuMq"
OUTBOUND_TABLE_ID = "tblYdrsbDiXLrkhy"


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
    text = str(value).replace(",", "").strip()
    try:
        return float(text)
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


def month_key(*values):
    for value in values:
        text = text_value(value)
        if not text:
            continue
        if re.match(r"^\d{4}-\d{1,2}", text):
            year, month = text.split("-")[:2]
            return f"{int(year):04d}-{int(month):02d}"
        if re.match(r"^\d{4}/\d{1,2}", text):
            year, month = text.split("/")[:2]
            return f"{int(year):04d}-{int(month):02d}"
        if re.match(r"^\d+(\.\d+)?E\+\d+$", text, re.I) or text.isdigit():
            date = date_value(value)
            if re.match(r"^\d{4}-\d{2}", date):
                return date[:7]
        match = re.search(r"(\d{4}).{0,3?}(\d{1,2})", text)
        if match:
            return f"{int(match.group(1)):04d}-{int(match.group(2)):02d}"
    return "(空)"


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


def add_order_status_lookup_map(outbound_maps, order_fields):
    order_maps = option_maps(order_fields)
    if "订单状态" in order_maps:
        outbound_maps["订单状态"] = order_maps["订单状态"]


def field_text(record, field_name, maps):
    raw = (record.get("fields") or {}).get(field_name)
    fmap = maps.get(field_name) or {}
    if isinstance(raw, list):
        return " ".join(field_text({"fields": {field_name: item}}, field_name, maps) for item in raw).strip()
    text = text_value(raw)
    return fmap.get(text, fmap.get(text.lower(), text)).strip()


def load_backup_table(data, table_id):
    for table in data["tables"]:
        if table["table"].get("table_id") == table_id:
            return table
    raise RuntimeError(f"Backup table not found: {table_id}")


def aggregate_orders(records, maps=None):
    monthly = defaultdict(lambda: defaultdict(float))
    details = []
    for record in records:
        fields = record.get("fields") or {}
        month = month_key(fields.get("下单月份"), fields.get("下单日期"), fields.get("发货日期"))
        status = field_text(record, "订单状态", maps or {}) if maps else text_value(fields.get("订单状态"))
        row = {
            "record_id": record.get("record_id") or record.get("id"),
            "订单编号": text_value(fields.get("订单编号")),
            "月份": month,
            "订单状态": status,
            "售价": number_value(fields.get("售价")),
            "AI售价": number_value(fields.get("AI售价")),
            "订单成本": number_value(fields.get("订单成本")),
            "运费": number_value(fields.get("运费")),
            "毛利润": number_value(fields.get("毛利润")),
            "订单总成本（批次）": number_value(fields.get("订单总成本（批次）")),
            "订单利润（批次）": number_value(fields.get("订单利润（批次）")),
            "【算】订单实际总成本": number_value(fields.get("【算】订单实际总成本")),
            "【算】订单预估总成本": number_value(fields.get("【算】订单预估总成本")),
            "【算】订单实际利润": number_value(fields.get("【算】订单实际利润")),
            "其他费用": number_value(fields.get("其他费用")),
        }
        details.append(row)
        monthly[month]["订单数"] += 1
        for key in row:
            if key not in {"record_id", "订单编号", "月份", "订单状态"}:
                monthly[month][key] += row[key]
    return monthly, details


def aggregate_outbound(records, maps=None):
    monthly = defaultdict(lambda: defaultdict(float))
    details = []
    for record in records:
        fields = record.get("fields") or {}
        month = month_key(fields.get("出库日期"))
        status = field_text(record, "订单状态", maps or {}) if maps else text_value(fields.get("订单状态"))
        row = {
            "record_id": record.get("record_id") or record.get("id"),
            "订单明细编号": text_value(fields.get("订单明细编号")),
            "月份": month,
            "订单状态": status,
            "出库数量": number_value(fields.get("出库数量")),
            "实际售价(分摊）": number_value(fields.get("实际售价(分摊）")),
            "商品利润": number_value(fields.get("商品利润")),
            "出库成本": number_value(fields.get("出库成本")),
            "最终出库成本": number_value(fields.get("最终出库成本")),
            "【算】实际出库成本": number_value(fields.get("【算】实际出库成本")),
            "【算】预估出库成本": number_value(fields.get("【算】预估出库成本")),
        }
        details.append(row)
        monthly[month]["出库明细数"] += 1
        for key in row:
            if key not in {"record_id", "订单明细编号", "月份", "订单状态"}:
                monthly[month][key] += row[key]
    return monthly, details


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row.keys()}) or ["empty"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    backup = json.loads(BACKUP_PATH.read_text(encoding="utf-8"))
    backup_order = load_backup_table(backup, ORDER_TABLE_ID)
    backup_outbound = load_backup_table(backup, OUTBOUND_TABLE_ID)

    current_order_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER_TABLE_ID}/fields?page_size=100")
    current_outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND_TABLE_ID}/fields?page_size=100")
    current_order_maps = option_maps(current_order_fields)
    current_outbound_maps = option_maps(current_outbound_fields)
    add_order_status_lookup_map(current_outbound_maps, current_order_fields)

    current_orders = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER_TABLE_ID}/records?page_size=500")
    current_outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND_TABLE_ID}/records?page_size=500")

    old_order_monthly, old_order_details = aggregate_orders(backup_order["records"])
    old_out_monthly, old_out_details = aggregate_outbound(backup_outbound["records"])
    cur_order_monthly, cur_order_details = aggregate_orders(current_orders, current_order_maps)
    cur_out_monthly, cur_out_details = aggregate_outbound(current_outbound, current_outbound_maps)

    months = sorted(set(old_order_monthly) | set(old_out_monthly) | set(cur_order_monthly) | set(cur_out_monthly))
    rows = []
    for month in months:
        row = {"月份": month}
        for prefix, source in (
            ("旧订单", old_order_monthly),
            ("旧出库", old_out_monthly),
            ("当前订单", cur_order_monthly),
            ("当前出库", cur_out_monthly),
        ):
            for key, value in source.get(month, {}).items():
                row[f"{prefix}_{key}"] = round(value, 6)
        row["差异_订单毛利润_当前旧"] = round(row.get("当前订单_毛利润", 0) - row.get("旧订单_毛利润", 0), 6)
        row["差异_订单实际利润_当前旧毛利"] = round(row.get("当前订单_【算】订单实际利润", 0) - row.get("旧订单_毛利润", 0), 6)
        row["差异_出库商品利润_当前旧"] = round(row.get("当前出库_商品利润", 0) - row.get("旧出库_商品利润", 0), 6)
        row["差异_出库售价_当前旧"] = round(row.get("当前出库_实际售价(分摊）", 0) - row.get("旧出库_实际售价(分摊）", 0), 6)
        rows.append(row)

    write_csv(OUT_DIR / "monthly_profit_reconciliation.csv", rows)
    write_csv(OUT_DIR / "old_order_details.csv", old_order_details)
    write_csv(OUT_DIR / "current_order_details.csv", cur_order_details)
    write_csv(OUT_DIR / "old_outbound_details.csv", old_out_details)
    write_csv(OUT_DIR / "current_outbound_details.csv", cur_out_details)

    focus = [row for row in rows if row["月份"] in {"2026-04", "2026-05", "2025-04", "2025-05"}]
    summary = {
        "backup": str(BACKUP_PATH),
        "out_dir": str(OUT_DIR),
        "months": months,
        "focus": focus,
        "csv": str(OUT_DIR / "monthly_profit_reconciliation.csv"),
    }
    (OUT_DIR / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
