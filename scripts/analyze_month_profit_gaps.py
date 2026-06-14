import csv
import json
import re
from collections import defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND = "tblYdrsbDiXLrkhy"
ORDER = "tblLu9VwlHhUGuMq"
BASE = Path("data/feishu_backups/profit_reconciliation")
OUT_DIR = BASE / "month_gap_drilldown"
FOCUS_MONTHS = {"2025-03", "2026-03", "2026-04", "2026-05"}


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
        return float(value or 0)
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


def base_line(line):
    return re.sub(r"-拆\d+$", "", line or "")


def load_live_outbound_meta():
    rows = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    meta = {}
    for record in rows:
        fields = record.get("fields") or {}
        line = text_value(fields.get("订单明细编号"))
        if not line:
            continue
        meta[line] = {
            "商品名称": text_value(fields.get("商品名称")) or text_value(fields.get("商品名称（手动）")),
            "订单编号": text_value(fields.get("订单表")),
            "库存处理状态": text_value(fields.get("【填】库存处理状态")),
            "出库批次": text_value(fields.get("出库批次")),
            "排查备注": text_value(fields.get("【查】出库批次排查备注")),
        }
    return meta


def compare_orders(old_rows, cur_rows):
    old = {row["订单编号"]: row for row in old_rows}
    cur = {row["订单编号"]: row for row in cur_rows}
    out = []
    for order_no in sorted(set(old) | set(cur)):
        o = old.get(order_no, {})
        c = cur.get(order_no, {})
        month = c.get("月份") or o.get("月份")
        if month not in FOCUS_MONTHS:
            continue
        keys = ["售价", "AI售价", "订单成本", "运费", "其他费用", "毛利润", "【算】订单实际总成本", "【算】订单预估总成本", "【算】订单实际利润"]
        diffs = {f"差异_{key}": round(num(c.get(key)) - num(o.get(key)), 6) for key in keys}
        if order_no not in old or order_no not in cur or any(abs(v) > 0.01 for v in diffs.values()):
            out.append({
                "月份": month,
                "订单编号": order_no,
                "旧存在": "是" if order_no in old else "",
                "当前存在": "是" if order_no in cur else "",
                "旧订单状态": o.get("订单状态", ""),
                "当前订单状态": c.get("订单状态", ""),
                **{f"旧_{key}": o.get(key, "") for key in keys},
                **{f"当前_{key}": c.get(key, "") for key in keys},
                **diffs,
            })
    return out


def compare_outbound(old_rows, cur_rows, meta):
    old_by_base = defaultdict(lambda: defaultdict(float))
    cur_by_base = defaultdict(lambda: defaultdict(float))
    old_month = {}
    cur_month = {}
    old_lines = defaultdict(list)
    cur_lines = defaultdict(list)
    fields = ["出库数量", "实际售价(分摊）", "商品利润", "出库成本", "最终出库成本", "【算】实际出库成本", "【算】预估出库成本"]
    for row in old_rows:
        b = base_line(row["订单明细编号"])
        old_month[b] = row["月份"]
        old_lines[b].append(row["订单明细编号"])
        for field in fields:
            old_by_base[b][field] += num(row.get(field))
    for row in cur_rows:
        b = base_line(row["订单明细编号"])
        cur_month[b] = row["月份"]
        cur_lines[b].append(row["订单明细编号"])
        for field in fields:
            cur_by_base[b][field] += num(row.get(field))

    out = []
    for b in sorted(set(old_by_base) | set(cur_by_base)):
        month = cur_month.get(b) or old_month.get(b)
        if month not in FOCUS_MONTHS:
            continue
        diffs = {f"差异_{field}": round(cur_by_base[b][field] - old_by_base[b][field], 6) for field in fields}
        if b not in old_by_base or b not in cur_by_base or any(abs(v) > 0.01 for v in diffs.values()):
            m = meta.get(b, {})
            out.append({
                "月份": month,
                "父订单明细编号": b,
                "旧存在": "是" if b in old_by_base else "",
                "当前存在": "是" if b in cur_by_base else "",
                "旧明细": " / ".join(old_lines.get(b, [])),
                "当前明细": " / ".join(cur_lines.get(b, [])),
                "商品名称": m.get("商品名称", ""),
                "订单编号": m.get("订单编号", ""),
                "库存处理状态": m.get("库存处理状态", ""),
                "出库批次": m.get("出库批次", ""),
                "排查备注": m.get("排查备注", ""),
                **{f"旧_{field}": round(old_by_base[b][field], 6) for field in fields},
                **{f"当前_{field}": round(cur_by_base[b][field], 6) for field in fields},
                **diffs,
            })
    return out


def summarize_by_month(rows, key_fields):
    summary = defaultdict(lambda: defaultdict(float))
    for row in rows:
        month = row["月份"]
        summary[month]["条数"] += 1
        for key in key_fields:
            summary[month][key] += num(row.get(key))
    return [{"月份": month, **{k: round(v, 6) for k, v in data.items()}} for month, data in sorted(summary.items())]


def main():
    old_orders = read_csv(BASE / "old_order_details.csv")
    cur_orders = read_csv(BASE / "current_order_details.csv")
    old_out = read_csv(BASE / "old_outbound_details.csv")
    cur_out = read_csv(BASE / "current_outbound_details.csv")
    meta = load_live_outbound_meta()

    order_diffs = compare_orders(old_orders, cur_orders)
    out_diffs = compare_outbound(old_out, cur_out, meta)
    order_diffs.sort(key=lambda r: (r["月份"], -abs(num(r.get("差异_毛利润"))), r["订单编号"]))
    out_diffs.sort(key=lambda r: (r["月份"], -abs(num(r.get("差异_商品利润"))), r["父订单明细编号"]))

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    write_csv(OUT_DIR / "order_level_differences.csv", order_diffs)
    write_csv(OUT_DIR / "outbound_line_differences.csv", out_diffs)
    order_summary = summarize_by_month(order_diffs, ["差异_售价", "差异_订单成本", "差异_运费", "差异_毛利润"])
    out_summary = summarize_by_month(out_diffs, ["差异_出库数量", "差异_实际售价(分摊）", "差异_商品利润", "差异_最终出库成本"])
    write_csv(OUT_DIR / "order_level_difference_summary.csv", order_summary)
    write_csv(OUT_DIR / "outbound_line_difference_summary.csv", out_summary)
    result = {
        "order_diff_rows": len(order_diffs),
        "outbound_diff_rows": len(out_diffs),
        "order_summary": order_summary,
        "outbound_summary": out_summary,
        "files": {
            "orders": str(OUT_DIR / "order_level_differences.csv"),
            "outbound": str(OUT_DIR / "outbound_line_differences.csv"),
        },
    }
    (OUT_DIR / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
