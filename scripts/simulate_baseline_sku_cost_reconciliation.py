import csv
import json
from collections import defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
SKU = "tblEuHjWUyEMAlmP"
OUTBOUND = "tblYdrsbDiXLrkhy"
ORDER = "tblLu9VwlHhUGuMq"
RECON_DIR = Path("data/feishu_backups/profit_reconciliation")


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


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as fp:
        return list(csv.DictReader(fp))


def num(value):
    try:
        return float(str(value).replace(",", "").strip() or 0)
    except ValueError:
        return 0.0


def main():
    sku_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU}/records?page_size=500")
    outbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    order_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/fields?page_size=100")
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    maps = option_maps(outbound_fields)
    order_maps = option_maps(order_fields)
    if "订单状态" in order_maps:
        maps["订单状态"] = order_maps["订单状态"]

    sku_price = {}
    for record in sku_records:
        fields = record.get("fields") or {}
        sku_price[record["record_id"]] = number_value(fields.get("官方售价（元）"))

    old_orders = {row["订单编号"]: row for row in read_csv(RECON_DIR / "old_order_details.csv") if row.get("订单编号")}
    current_orders = {row["订单编号"]: row for row in read_csv(RECON_DIR / "current_order_details.csv") if row.get("订单编号")}

    by_order = defaultdict(lambda: defaultdict(float))
    details = []
    missing_price = []
    for record in outbound_records:
        fields = record.get("fields") or {}
        order_no = text_value(fields.get("订单表"))
        # The linked text is the order number in current data.
        qty = number_value(fields.get("出库数量"))
        sku_id = text_value(fields.get("出库标准SKU_ID"))
        price = sku_price.get(sku_id, 0.0)
        cost = qty * price
        by_order[order_no]["baseline_sku_cost"] += cost
        by_order[order_no]["out_qty"] += qty
        by_order[order_no]["lines"] += 1
        row = {
            "record_id": record["record_id"],
            "订单编号": order_no,
            "订单明细编号": text_value(fields.get("订单明细编号")),
            "订单状态": field_text(record, "订单状态", maps),
            "商品名称": text_value(fields.get("商品名称")) or text_value(fields.get("商品名称（手动）")),
            "出库数量": qty,
            "出库标准SKU_ID": sku_id,
            "SKU官方售价": price,
            "模拟SKU基准成本": cost,
            "当前出库实际总成本": number_value(fields.get("出库实际总成本")),
            "当前实际出库成本": number_value(fields.get("【算】实际出库成本")),
            "当前预估出库成本": number_value(fields.get("【算】预估出库成本")),
        }
        details.append(row)
        if qty > 0 and price <= 0 and "满赠" not in row["商品名称"] and "免费" not in row["商品名称"] and "特典" not in row["商品名称"]:
            missing_price.append(row)

    order_rows = []
    monthly = defaultdict(lambda: defaultdict(float))
    for order_no in sorted(set(old_orders) | set(current_orders) | set(by_order)):
        old = old_orders.get(order_no, {})
        cur = current_orders.get(order_no, {})
        month = cur.get("月份") or old.get("月份") or "(空)"
        sale = num(cur.get("售价")) or num(old.get("售价"))
        baseline_cost = by_order[order_no]["baseline_sku_cost"]
        row = {
            "订单编号": order_no,
            "月份": month,
            "旧订单成本": num(old.get("订单成本")),
            "当前订单成本": num(cur.get("订单成本")),
            "模拟SKU基准成本": baseline_cost,
            "旧毛利润": num(old.get("毛利润")),
            "当前毛利润": num(cur.get("毛利润")),
            "模拟SKU基准毛利": sale - baseline_cost,
            "售价": sale,
            "出库明细数": by_order[order_no]["lines"],
            "出库数量": by_order[order_no]["out_qty"],
        }
        row["模拟成本_vs_旧成本"] = row["模拟SKU基准成本"] - row["旧订单成本"]
        row["模拟毛利_vs_旧毛利"] = row["模拟SKU基准毛利"] - row["旧毛利润"]
        order_rows.append(row)
        monthly[month]["订单数"] += 1
        for key in ("售价", "旧订单成本", "当前订单成本", "模拟SKU基准成本", "旧毛利润", "当前毛利润", "模拟SKU基准毛利"):
            monthly[month][key] += row[key]

    month_rows = []
    for month in sorted(monthly):
        row = {"月份": month, **{key: round(value, 6) for key, value in monthly[month].items()}}
        row["模拟成本_vs_旧成本"] = round(row.get("模拟SKU基准成本", 0) - row.get("旧订单成本", 0), 6)
        row["模拟毛利_vs_旧毛利"] = round(row.get("模拟SKU基准毛利", 0) - row.get("旧毛利润", 0), 6)
        row["当前毛利_vs_旧毛利"] = round(row.get("当前毛利润", 0) - row.get("旧毛利润", 0), 6)
        month_rows.append(row)

    write_csv(RECON_DIR / "simulated_baseline_sku_order_costs.csv", order_rows)
    write_csv(RECON_DIR / "simulated_baseline_sku_monthly.csv", month_rows)
    write_csv(RECON_DIR / "simulated_baseline_sku_outbound_details.csv", details)
    write_csv(RECON_DIR / "simulated_baseline_missing_sku_price.csv", missing_price)
    focus = [row for row in month_rows if row["月份"] in {"2026-04", "2026-05", "2025-05"}]
    summary = {
        "focus": focus,
        "missing_nonfree_sku_price_count": len(missing_price),
        "monthly_csv": str(RECON_DIR / "simulated_baseline_sku_monthly.csv"),
        "order_csv": str(RECON_DIR / "simulated_baseline_sku_order_costs.csv"),
        "missing_price_csv": str(RECON_DIR / "simulated_baseline_missing_sku_price.csv"),
    }
    (RECON_DIR / "simulated_baseline_sku_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
