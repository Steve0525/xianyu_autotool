import json
import time
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
ORDER = "tblLu9VwlHhUGuMq"
OUTBOUND = "tblYdrsbDiXLrkhy"
OUT_DIR = Path("data/feishu_backups/order_refund_fixes")
ORDER_NO = "CO-03581"
REFUND_LINES = {"O-08647": 50, "O-08648": 50}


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


def append_note(old_note, note):
    return f"{old_note}\n{note}" if old_note else note


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    readable = datetime.now().strftime("%Y-%m-%d %H:%M")

    orders = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/records?page_size=500")
    outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")

    order = next((r for r in orders if text_value((r.get("fields") or {}).get("订单编号")) == ORDER_NO), None)
    lines = {
        text_value((r.get("fields") or {}).get("订单明细编号")): r
        for r in outbound
        if text_value((r.get("fields") or {}).get("订单明细编号")) in REFUND_LINES
    }
    missing = [line for line in REFUND_LINES if line not in lines]
    if not order or missing:
        raise RuntimeError(f"missing order={not bool(order)} missing_lines={missing}")

    backup = {"order": order, "lines": lines}
    backup_path = OUT_DIR / f"{ORDER_NO}_backup_{stamp}.json"
    backup_path.write_text(json.dumps(backup, ensure_ascii=False, indent=2), encoding="utf-8")

    updates = []
    for line_no, refund in REFUND_LINES.items():
        record = lines[line_no]
        fields = record.get("fields") or {}
        note = f"{readable} 订单 {ORDER_NO} 整单取消退款，退款金额按明细分摊；本行退款 {refund}。"
        updates.append(
            {
                "record_id": record["record_id"],
                "fields": {
                    "【填】退款金额": refund,
                    "【填】库存处理状态": "已退款取消",
                    "【填】售后备注": append_note(text_value(fields.get("【填】售后备注")), note),
                },
            }
        )

    request_json(
        "POST",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records/batch_update",
        body={"records": updates},
    )
    time.sleep(1)

    order_fields = order.get("fields") or {}
    order_note = f"{readable} 整单取消退款，退款总额 100；退款金额已分摊至 {', '.join(REFUND_LINES)}。"
    request_json(
        "POST",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/records/batch_update",
        body={
            "records": [
                {
                    "record_id": order["record_id"],
                    "fields": {
                        "成本状态": "正常",
                        "售后/排查备注": append_note(text_value(order_fields.get("售后/排查备注")), order_note),
                    },
                }
            ]
        },
    )
    time.sleep(1)

    result = {
        "backup": str(backup_path),
        "order": ORDER_NO,
        "line_refunds": REFUND_LINES,
        "total_refund": sum(REFUND_LINES.values()),
    }
    result_path = OUT_DIR / f"{ORDER_NO}_result_{stamp}.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
