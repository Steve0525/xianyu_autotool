import csv
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
ORDER_TABLE_ID = "tblLu9VwlHhUGuMq"
OUTBOUND_TABLE_ID = "tblYdrsbDiXLrkhy"
OUT_DIR = Path("data/feishu_backups/refund_chain_audit")


def text_value(value):
    if value is None:
        return ""
    if isinstance(value, list):
        return " ".join(text_value(item) for item in value).strip()
    if isinstance(value, dict):
        for key in ("text", "name", "value", "number"):
            if key in value:
                return text_value(value[key])
        if "record_ids" in value:
            return " ".join(value.get("record_ids") or [])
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
    if isinstance(value, dict):
        return value.get("record_ids") or []
    if isinstance(value, list):
        ids = []
        for item in value:
            ids.extend(link_ids(item))
        return ids
    return []


def first_existing(fields, names):
    for name in names:
        if name in fields:
            return fields.get(name)
    return None


def is_cancel_like(status):
    return any(key in status for key in ("取消", "退款", "关闭"))


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    orders = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER_TABLE_ID}/records?page_size=500")
    outbounds = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND_TABLE_ID}/records?page_size=500")

    outbounds_by_order = defaultdict(list)
    for record in outbounds:
        fields = record.get("fields") or {}
        for order_id in link_ids(first_existing(fields, ("订单", "订单表", "关联订单"))):
            outbounds_by_order[order_id].append(record)

    rows = []
    counters = defaultdict(int)
    for order in orders:
        fields = order.get("fields") or {}
        status = text_value(first_existing(fields, ("订单状态", "状态")))
        if not is_cancel_like(status):
            continue
        children = outbounds_by_order.get(order["record_id"], [])
        refund = number_value(first_existing(fields, ("【算】退款金额", "退款金额")))
        sale = number_value(first_existing(fields, ("售价", "订单实收金额", "实收金额", "订单总售价")))
        net = number_value(first_existing(fields, ("【算】订单净收入", "订单净收入")))
        actual_cost = number_value(first_existing(fields, ("【算】订单实际总成本", "订单实际总成本")))
        actual_profit = text_value(first_existing(fields, ("【算】订单实际利润", "订单实际利润")))
        locked = sum(number_value((row.get("fields") or {}).get("【算】锁定数量")) for row in children)
        deducted = sum(number_value((row.get("fields") or {}).get("【算】有效扣减数量")) for row in children)
        outbound_refund = sum(number_value(first_existing(row.get("fields") or {}, ("【填】退款金额", "退款金额"))) for row in children)
        bad_children = []
        for child in children:
            cf = child.get("fields") or {}
            inv_status = text_value(first_existing(cf, ("【填】库存处理状态", "库存处理状态")))
            qty = number_value(cf.get("出库数量"))
            if inv_status not in {"已取消不扣库", "已退款取消", "无需扣库", "已退回入库"}:
                bad_children.append(
                    f"{text_value(first_existing(cf, ('订单明细编号', '出库ID', '出库编号')))}|{inv_status}|{text_value(cf.get('商品名称'))}|{qty:g}"
                )

        issue = []
        if refund <= 0 and sale > 0:
            issue.append("取消/退款订单但退款金额为0")
        if outbound_refund != refund:
            issue.append("订单退款汇总与出库退款金额不一致")
        if locked or deducted:
            issue.append("取消/退款订单仍锁定或扣减库存")
        if bad_children:
            issue.append("出库手填状态未标记取消/退款/无需扣库")
        if net == sale and refund > 0:
            issue.append("净收入疑似未扣退款")
        for item in issue:
            counters[item] += 1
        rows.append(
            {
                "问题": "；".join(issue) or "未发现明显问题",
                "订单记录ID": order["record_id"],
                "订单编号": text_value(first_existing(fields, ("订单编号", "订单ID", "订单号"))),
                "客户名称": text_value(first_existing(fields, ("客户名称", "客户", "买家昵称"))),
                "订单状态": status,
                "售价": sale,
                "订单退款金额": refund,
                "出库退款金额合计": outbound_refund,
                "订单净收入": net,
                "订单实际总成本": actual_cost,
                "订单实际利润": actual_profit,
                "出库条数": len(children),
                "锁定数量合计": locked,
                "有效扣减数量合计": deducted,
                "未取消出库明细": " || ".join(bad_children),
            }
        )

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    csv_path = OUT_DIR / f"cancel_refund_chain_{stamp}.csv"
    json_path = OUT_DIR / f"cancel_refund_chain_summary_{stamp}.json"
    fieldnames = list(rows[0].keys()) if rows else ["empty"]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    summary = {
        "cancel_like_orders": len(rows),
        "issue_counter": dict(counters),
        "sample": rows[:30],
        "files": {"detail": str(csv_path), "summary": str(json_path)},
    }
    json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
