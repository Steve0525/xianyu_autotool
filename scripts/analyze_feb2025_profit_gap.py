import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND = "tblYdrsbDiXLrkhy"
RECON = Path("data/feishu_backups/profit_reconciliation")
OUT_DIR = RECON / "feb2025_gap"
OUT_CSV = OUT_DIR / "feb2025_outbound_profit_gap.csv"
SUMMARY_JSON = OUT_DIR / "feb2025_profit_gap_summary.json"


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as fp:
        return list(csv.DictReader(fp))


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row.keys()}) or ["empty"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def num(value):
    try:
        return float(str(value).replace(",", "").strip() or 0)
    except ValueError:
        return 0.0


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


def link_ids(value):
    ids = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                ids.extend(item.get("record_ids") or [])
    elif isinstance(value, dict):
        ids.extend(value.get("record_ids") or [])
    return ids


def main():
    old_rows = read_csv(RECON / "old_outbound_details.csv")
    cur_rows = read_csv(RECON / "current_outbound_details.csv")
    old_by_line = {row["订单明细编号"]: row for row in old_rows if row.get("月份") == "2025-02"}
    cur_by_line = {row["订单明细编号"]: row for row in cur_rows if row.get("月份") == "2025-02"}

    outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    outbound_by_line = {}
    for record in outbound:
        fields = record.get("fields") or {}
        line = text_value(fields.get("订单明细编号"))
        if line:
            outbound_by_line[line] = fields

    rows = []
    for line in sorted(set(old_by_line) | set(cur_by_line)):
        old = old_by_line.get(line, {})
        cur = cur_by_line.get(line, {})
        fields = outbound_by_line.get(line, {})
        old_profit = num(old.get("商品利润"))
        cur_profit = num(cur.get("商品利润"))
        old_cost = num(old.get("实际售价(分摊）")) - old_profit
        cur_cost = num(cur.get("最终出库成本"))
        row = {
            "订单明细编号": line,
            "商品名称": text_value(fields.get("商品名称")) or text_value(fields.get("商品名称（手动）")),
            "订单表": text_value(fields.get("订单表")),
            "订单状态": text_value(fields.get("订单状态")),
            "库存处理状态": text_value(fields.get("【填】库存处理状态")),
            "出库数量": num(cur.get("出库数量") or old.get("出库数量")),
            "出库批次": " / ".join(link_ids(fields.get("出库批次"))),
            "出库标准SKU_ID": text_value(fields.get("出库标准SKU_ID")),
            "货品编号": text_value(fields.get("货品编号")),
            "批次实际单件成本": num(fields.get("批次实际单件成本")),
            "旧实际售价分摊": num(old.get("实际售价(分摊）")),
            "当前实际售价分摊": num(cur.get("实际售价(分摊）")),
            "旧商品利润": old_profit,
            "当前商品利润": cur_profit,
            "利润差异_当前减旧": cur_profit - old_profit,
            "旧折算成本": old_cost,
            "当前最终出库成本": cur_cost,
            "成本差异_当前减旧": cur_cost - old_cost,
            "当前预估出库成本": num(cur.get("【算】预估出库成本")),
            "当前实际出库成本": num(cur.get("【算】实际出库成本")),
            "当前出库成本_批次": num(cur.get("出库成本")),
            "售价差异_当前减旧": num(cur.get("实际售价(分摊）")) - num(old.get("实际售价(分摊）")),
        }
        rows.append(row)

    write_csv(OUT_CSV, rows)
    top = sorted(rows, key=lambda row: abs(row["利润差异_当前减旧"]), reverse=True)[:30]
    by_status = defaultdict(float)
    by_item = defaultdict(float)
    for row in rows:
        by_status[row["库存处理状态"]] += row["利润差异_当前减旧"]
        by_item[row["商品名称"]] += row["利润差异_当前减旧"]
    summary = {
        "csv": str(OUT_CSV),
        "rows": len(rows),
        "profit_delta_sum": round(sum(row["利润差异_当前减旧"] for row in rows), 6),
        "cost_delta_sum": round(sum(row["成本差异_当前减旧"] for row in rows), 6),
        "sale_delta_sum": round(sum(row["售价差异_当前减旧"] for row in rows), 6),
        "by_inventory_status": dict(sorted(by_status.items(), key=lambda item: abs(item[1]), reverse=True)),
        "top_items": dict(sorted(by_item.items(), key=lambda item: abs(item[1]), reverse=True)[:20]),
        "top_rows": top,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    SUMMARY_JSON.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
