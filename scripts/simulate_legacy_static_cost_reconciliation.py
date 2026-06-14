import csv
import json
import re
from collections import defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
BACKUP_PATH = Path("data/feishu_backups/feishu_backup_20260521_012220.json")
RECON_DIR = Path("data/feishu_backups/profit_reconciliation")
OUTBOUND = "tblYdrsbDiXLrkhy"
ORDER = "tblLu9VwlHhUGuMq"
SKU = "tblEuHjWUyEMAlmP"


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


def base_line_no(order_line_no):
    return re.sub(r"-拆\d+$", "", order_line_no or "")


def load_backup_table(table_id):
    data = json.loads(BACKUP_PATH.read_text(encoding="utf-8"))
    return next(item for item in data["tables"] if item["table"]["table_id"] == table_id)


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as fp:
        return list(csv.DictReader(fp))


def num(value):
    try:
        return float(str(value).replace(",", "").strip() or 0)
    except ValueError:
        return 0.0


def write_csv(path, rows):
    fieldnames = sorted({key for row in rows for key in row.keys()}) or ["empty"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main():
    backup_outbound = load_backup_table(OUTBOUND)["records"]
    backup_line = {}
    for record in backup_outbound:
        fields = record.get("fields") or {}
        line_no = text_value(fields.get("订单明细编号"))
        qty = number_value(fields.get("出库数量"))
        old_total = number_value(fields.get("出库总价"))
        old_unit = old_total / qty if qty else number_value(fields.get("单价"))
        backup_line[line_no] = {
            "旧出库数量": qty,
            "旧出库总价": old_total,
            "旧单位基准成本": old_unit,
            "旧商品利润": number_value(fields.get("商品利润")),
            "旧实际售价分摊": number_value(fields.get("实际售价(分摊）")),
        }

    sku_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU}/records?page_size=500")
    sku_price = {record["record_id"]: number_value((record.get("fields") or {}).get("官方售价（元）")) for record in sku_records}

    outbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    order_rows = {row["订单编号"]: row for row in read_csv(RECON_DIR / "old_order_details.csv") if row.get("订单编号")}
    current_orders = {row["订单编号"]: row for row in read_csv(RECON_DIR / "current_order_details.csv") if row.get("订单编号")}

    by_order = defaultdict(lambda: defaultdict(float))
    details = []
    no_legacy_no_sku = []
    for record in outbound_records:
        fields = record.get("fields") or {}
        line_no = text_value(fields.get("订单明细编号"))
        base_no = base_line_no(line_no)
        qty = number_value(fields.get("出库数量"))
        order_no = text_value(fields.get("订单表"))
        sku_id = text_value(fields.get("出库标准SKU_ID"))
        legacy = backup_line.get(base_no)
        if legacy:
            unit_cost = legacy["旧单位基准成本"]
            source = "旧备份静态单位成本"
        elif sku_price.get(sku_id, 0) > 0:
            unit_cost = sku_price[sku_id]
            source = "当前SKU基准成本"
        else:
            unit_cost = 0.0
            source = "待补成本"
        cost = qty * unit_cost
        by_order[order_no]["legacy_static_cost"] += cost
        by_order[order_no]["lines"] += 1
        by_order[order_no]["qty"] += qty
        row = {
            "record_id": record["record_id"],
            "订单编号": order_no,
            "订单明细编号": line_no,
            "父订单明细编号": base_no,
            "商品名称": text_value(fields.get("商品名称")) or text_value(fields.get("商品名称（手动）")),
            "出库数量": qty,
            "成本来源": source,
            "单位成本": unit_cost,
            "模拟旧口径成本": cost,
            "旧备份原数量": legacy["旧出库数量"] if legacy else "",
            "旧备份原总成本": legacy["旧出库总价"] if legacy else "",
        }
        details.append(row)
        if source == "待补成本" and qty > 0:
            no_legacy_no_sku.append(row)

    order_out = []
    monthly = defaultdict(lambda: defaultdict(float))
    for order_no in sorted(set(order_rows) | set(current_orders) | set(by_order)):
        old = order_rows.get(order_no, {})
        cur = current_orders.get(order_no, {})
        month = cur.get("月份") or old.get("月份") or "(空)"
        sale = num(cur.get("售价")) or num(old.get("售价"))
        cost = by_order[order_no]["legacy_static_cost"]
        row = {
            "订单编号": order_no,
            "月份": month,
            "售价": sale,
            "旧订单成本": num(old.get("订单成本")),
            "当前订单成本": num(cur.get("订单成本")),
            "模拟旧口径静态成本": cost,
            "旧毛利润": num(old.get("毛利润")),
            "当前毛利润": num(cur.get("毛利润")),
            "模拟旧口径毛利": sale - cost,
            "出库明细数": by_order[order_no]["lines"],
        }
        row["模拟成本_vs_旧成本"] = row["模拟旧口径静态成本"] - row["旧订单成本"]
        row["模拟毛利_vs_旧毛利"] = row["模拟旧口径毛利"] - row["旧毛利润"]
        order_out.append(row)
        monthly[month]["订单数"] += 1
        for key in ("售价", "旧订单成本", "当前订单成本", "模拟旧口径静态成本", "旧毛利润", "当前毛利润", "模拟旧口径毛利"):
            monthly[month][key] += row[key]

    month_rows = []
    for month in sorted(monthly):
        row = {"月份": month, **{key: round(value, 6) for key, value in monthly[month].items()}}
        row["模拟成本_vs_旧成本"] = round(row.get("模拟旧口径静态成本", 0) - row.get("旧订单成本", 0), 6)
        row["模拟毛利_vs_旧毛利"] = round(row.get("模拟旧口径毛利", 0) - row.get("旧毛利润", 0), 6)
        row["当前毛利_vs_旧毛利"] = round(row.get("当前毛利润", 0) - row.get("旧毛利润", 0), 6)
        month_rows.append(row)

    write_csv(RECON_DIR / "simulated_legacy_static_monthly.csv", month_rows)
    write_csv(RECON_DIR / "simulated_legacy_static_order_costs.csv", order_out)
    write_csv(RECON_DIR / "simulated_legacy_static_outbound_details.csv", details)
    write_csv(RECON_DIR / "simulated_legacy_static_missing_cost.csv", no_legacy_no_sku)
    summary = {
        "focus": [row for row in month_rows if row["月份"] in {"2025-05", "2026-04", "2026-05"}],
        "missing_cost_count": len(no_legacy_no_sku),
        "monthly_csv": str(RECON_DIR / "simulated_legacy_static_monthly.csv"),
        "order_csv": str(RECON_DIR / "simulated_legacy_static_order_costs.csv"),
        "details_csv": str(RECON_DIR / "simulated_legacy_static_outbound_details.csv"),
        "missing_csv": str(RECON_DIR / "simulated_legacy_static_missing_cost.csv"),
    }
    (RECON_DIR / "simulated_legacy_static_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
