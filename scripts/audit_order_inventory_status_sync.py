import csv
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND_TABLE_ID = "tblYdrsbDiXLrkhy"
ORDER_TABLE_ID = "tblLu9VwlHhUGuMq"
OUT_DIR = Path("data/feishu_backups/status_sync_audit")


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


def write_csv(path, rows):
    fieldnames = [
        "问题类型",
        "出库记录ID",
        "出库编号",
        "订单编号",
        "客户名称",
        "订单状态",
        "库存处理状态",
        "建议库存处理状态",
        "商品名称",
        "出库数量",
        "出库批次",
        "批次商品名称",
        "批次异常提示",
        "备注",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def suggest_status(order_status):
    status = (order_status or "").strip()
    if status in {"已发货"}:
        return "已发货扣库"
    if status in {"确认签收", "交易成功", "已完成"}:
        return "已完成"
    if status in {"已分拣"}:
        return "已分拣"
    if status in {"收到订单", "待发货", "待处理"}:
        return "预占库存"
    if any(key in status for key in ("退款", "取消", "关闭")):
        return "已退款取消" if "退款" in status else "已取消不扣库"
    if any(key in status for key in ("退回", "退货")):
        return "已退回入库"
    return ""


def classify_problem(order_status, inventory_status):
    expected = suggest_status(order_status)
    if not expected:
        return "", expected

    shipped_like = expected in {"已发货扣库", "已完成"}
    locked_like = inventory_status in {"预占库存", "已分拣"}
    inactive_like = inventory_status in {"已取消不扣库", "已退款取消", "无需扣库", "已退回入库"}
    cancel_like = expected in {"已取消不扣库", "已退款取消"}

    if shipped_like and locked_like:
        return "订单已发货/完成，但库存仍是锁定状态", expected
    if shipped_like and inventory_status in {"", "待确认"}:
        return "订单已发货/完成，但库存状态未确认", expected
    if shipped_like and inactive_like:
        return "订单已发货/完成，但库存被标记为不扣库", expected
    if cancel_like and inventory_status not in {"已取消不扣库", "已退款取消", "无需扣库"}:
        return "订单取消/退款，但库存仍占用或扣减", expected
    if expected == "预占库存" and inventory_status in {"已发货扣库", "已完成"}:
        return "订单仍未发货，但库存已实际扣减", expected
    if expected == "已分拣" and inventory_status == "预占库存":
        return "订单已分拣，但库存仍停在预占", expected
    return "", expected


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    orders = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER_TABLE_ID}/records?page_size=500")
    outbounds = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND_TABLE_ID}/records?page_size=500")
    orders_by_id = {record["record_id"]: record for record in orders}

    rows = []
    combos = Counter()
    problem_counter = Counter()
    missing_order = []
    for record in outbounds:
        fields = record.get("fields") or {}
        order_ids = link_ids(first_existing(fields, ("订单", "订单表", "关联订单")))
        order_fields = (orders_by_id.get(order_ids[0], {}).get("fields") or {}) if order_ids else {}
        order_status = text_value(first_existing(order_fields, ("订单状态", "状态"))) or text_value(first_existing(fields, ("订单状态", "状态")))
        inventory_status = text_value(first_existing(fields, ("【填】库存处理状态", "库存处理状态")))
        problem, expected = classify_problem(order_status, inventory_status)
        combos[(order_status or "空", inventory_status or "空")] += number_value(fields.get("出库数量")) or 1

        if not order_ids:
            missing_order.append(record["record_id"])
        if problem:
            problem_counter[problem] += 1
            rows.append(
                {
                    "问题类型": problem,
                    "出库记录ID": record["record_id"],
                    "出库编号": text_value(first_existing(fields, ("出库编号", "出库ID"))),
                    "订单编号": text_value(first_existing(order_fields, ("订单编号", "订单ID", "订单号"))) or text_value(first_existing(fields, ("订单编号", "订单"))),
                    "客户名称": text_value(first_existing(order_fields, ("客户名称", "客户", "买家昵称"))) or text_value(first_existing(fields, ("客户名称", "客户", "买家昵称"))),
                    "订单状态": order_status,
                    "库存处理状态": inventory_status,
                    "建议库存处理状态": expected,
                    "商品名称": text_value(fields.get("商品名称")),
                    "出库数量": number_value(fields.get("出库数量")),
                    "出库批次": " / ".join(link_ids(fields.get("出库批次"))),
                    "批次商品名称": text_value(fields.get("批次商品名称")),
                    "批次异常提示": text_value(first_existing(fields, ("【查】批次异常提示", "批次异常提示"))),
                    "备注": text_value(first_existing(fields, ("备注", "【查】出库批次排查备注"))),
                }
            )

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    csv_path = OUT_DIR / f"order_inventory_status_sync_problems_{stamp}.csv"
    json_path = OUT_DIR / f"order_inventory_status_sync_summary_{stamp}.json"
    write_csv(csv_path, rows)
    combo_rows = [
        {"订单状态": key[0], "库存处理状态": key[1], "数量合计": value}
        for key, value in sorted(combos.items(), key=lambda item: (item[0][0], item[0][1]))
    ]
    combo_path = OUT_DIR / f"order_inventory_status_combos_{stamp}.csv"
    with combo_path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=["订单状态", "库存处理状态", "数量合计"])
        writer.writeheader()
        writer.writerows(combo_rows)

    summary = {
        "orders": len(orders),
        "outbounds": len(outbounds),
        "problem_records": len(rows),
        "problem_counter": dict(problem_counter),
        "missing_order_link_count": len(missing_order),
        "missing_order_link_sample": missing_order[:50],
        "status_combo_count": len(combos),
        "files": {
            "problems": str(csv_path),
            "status_combos": str(combo_path),
            "summary": str(json_path),
        },
    }
    json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
