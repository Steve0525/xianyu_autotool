import csv
import json
from pathlib import Path


RECON_DIR = Path("data/feishu_backups/profit_reconciliation")
OUT_CSV = RECON_DIR / "order_profit_differences.csv"
SUMMARY_JSON = RECON_DIR / "order_profit_difference_summary.json"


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
    old_rows = read_csv(RECON_DIR / "old_order_details.csv")
    cur_rows = read_csv(RECON_DIR / "current_order_details.csv")
    old_by_order = {row["订单编号"]: row for row in old_rows if row.get("订单编号")}
    cur_by_order = {row["订单编号"]: row for row in cur_rows if row.get("订单编号")}

    rows = []
    for order_no in sorted(set(old_by_order) | set(cur_by_order)):
        old = old_by_order.get(order_no, {})
        cur = cur_by_order.get(order_no, {})
        month = cur.get("月份") or old.get("月份")
        row = {
            "订单编号": order_no,
            "月份": month,
            "旧状态": old.get("订单状态", ""),
            "当前状态": cur.get("订单状态", ""),
            "旧售价": num(old.get("售价")),
            "当前售价": num(cur.get("售价")),
            "旧订单成本": num(old.get("订单成本")),
            "当前订单成本": num(cur.get("订单成本")),
            "当前实际总成本": num(cur.get("【算】订单实际总成本")),
            "当前预估总成本": num(cur.get("【算】订单预估总成本")),
            "旧毛利润": num(old.get("毛利润")),
            "当前毛利润": num(cur.get("毛利润")),
            "当前实际利润": num(cur.get("【算】订单实际利润")),
            "旧运费": num(old.get("运费")),
            "当前运费": num(cur.get("运费")),
            "是否旧缺失": "是" if not old else "否",
            "是否当前缺失": "是" if not cur else "否",
        }
        row["售价差异"] = row["当前售价"] - row["旧售价"]
        row["订单成本差异"] = row["当前订单成本"] - row["旧订单成本"]
        row["实际成本差异_相对旧成本"] = row["当前实际总成本"] - row["旧订单成本"]
        row["毛利润差异"] = row["当前毛利润"] - row["旧毛利润"]
        row["实际利润差异_相对旧毛利"] = row["当前实际利润"] - row["旧毛利润"]
        rows.append(row)

    write_csv(OUT_CSV, rows)
    focus = [row for row in rows if row["月份"] in {"2026-04", "2026-05"}]
    top_may = sorted([row for row in rows if row["月份"] == "2026-05"], key=lambda r: abs(r["毛利润差异"]), reverse=True)[:30]
    top_apr = sorted([row for row in rows if row["月份"] == "2026-04"], key=lambda r: abs(r["毛利润差异"]), reverse=True)[:30]
    summary = {
        "csv": str(OUT_CSV),
        "2026-05": {
            "orders": len([row for row in rows if row["月份"] == "2026-05"]),
            "sum_旧售价": sum(row["旧售价"] for row in rows if row["月份"] == "2026-05"),
            "sum_当前售价": sum(row["当前售价"] for row in rows if row["月份"] == "2026-05"),
            "sum_旧成本": sum(row["旧订单成本"] for row in rows if row["月份"] == "2026-05"),
            "sum_当前订单成本": sum(row["当前订单成本"] for row in rows if row["月份"] == "2026-05"),
            "sum_当前实际总成本": sum(row["当前实际总成本"] for row in rows if row["月份"] == "2026-05"),
            "sum_旧毛利": sum(row["旧毛利润"] for row in rows if row["月份"] == "2026-05"),
            "sum_当前毛利": sum(row["当前毛利润"] for row in rows if row["月份"] == "2026-05"),
        },
        "2026-04": {
            "orders": len([row for row in rows if row["月份"] == "2026-04"]),
            "sum_旧售价": sum(row["旧售价"] for row in rows if row["月份"] == "2026-04"),
            "sum_当前售价": sum(row["当前售价"] for row in rows if row["月份"] == "2026-04"),
            "sum_旧成本": sum(row["旧订单成本"] for row in rows if row["月份"] == "2026-04"),
            "sum_当前订单成本": sum(row["当前订单成本"] for row in rows if row["月份"] == "2026-04"),
            "sum_当前实际总成本": sum(row["当前实际总成本"] for row in rows if row["月份"] == "2026-04"),
            "sum_旧毛利": sum(row["旧毛利润"] for row in rows if row["月份"] == "2026-04"),
            "sum_当前毛利": sum(row["当前毛利润"] for row in rows if row["月份"] == "2026-04"),
        },
        "top_2026_05_by_margin_delta": top_may,
        "top_2026_04_by_margin_delta": top_apr,
    }
    SUMMARY_JSON.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
