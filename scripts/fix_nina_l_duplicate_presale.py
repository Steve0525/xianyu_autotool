import json
import time
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND = "tblYdrsbDiXLrkhy"
ORDER = "tblLu9VwlHhUGuMq"
OUT_DIR = Path("data/feishu_backups/nina_l_duplicate_presale_fix")

PRESALE_LINE = "O-07707"
PRESALE_ORDER = "CO-03326"
REAL_SHIPPED_LINE = "O-08243"
MAGIC_CAT_LINE = "O-08902"
FREED_BATCH_ID = "recvhHeTwLfRk1"
FREED_BATCH_TEXT = "IN-07491"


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


def field_by_name(fields, name):
    return next((field for field in fields if field.get("field_name") == name), None)


def ensure_text_field(table_id, name):
    fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields?page_size=100")
    existing = field_by_name(fields, name)
    if existing:
        return {"created": False, "field": existing}
    data = request_json(
        "POST",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields",
        body={"field_name": name, "type": 1},
    )
    time.sleep(1)
    return {"created": True, "field": data.get("field") or data}


def records_by_text(records, field_name):
    return {text_value((record.get("fields") or {}).get(field_name)): record for record in records}


def append_note(old_note, new_note):
    return f"{old_note}\n{new_note}" if old_note else new_note


def batch_update(table_id, updates):
    if not updates:
        return
    request_json(
        "POST",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/records/batch_update",
        body={"records": updates},
    )
    time.sleep(1)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    readable_stamp = datetime.now().strftime("%Y-%m-%d %H:%M")

    ensure_text_field(OUTBOUND, "【填】售后备注")
    ensure_text_field(ORDER, "售后/排查备注")

    outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    orders = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/records?page_size=500")

    outbound_by_line = records_by_text(outbound, "订单明细编号")
    order_by_no = records_by_text(orders, "订单编号")

    presale_line = outbound_by_line.get(PRESALE_LINE)
    real_line = outbound_by_line.get(REAL_SHIPPED_LINE)
    magic_line = outbound_by_line.get(MAGIC_CAT_LINE)
    presale_order = order_by_no.get(PRESALE_ORDER)

    missing = [
        name
        for name, record in {
            PRESALE_LINE: presale_line,
            REAL_SHIPPED_LINE: real_line,
            MAGIC_CAT_LINE: magic_line,
            PRESALE_ORDER: presale_order,
        }.items()
        if not record
    ]
    if missing:
        raise RuntimeError(f"Missing target records: {', '.join(missing)}")

    backup = {
        "created_at": readable_stamp,
        "reason": "Nina L duplicate presale: only one backend transaction for tbNick_e6u5z; presale order was left active and occupied stock.",
        "records": {
            PRESALE_LINE: presale_line,
            REAL_SHIPPED_LINE: real_line,
            MAGIC_CAT_LINE: magic_line,
            PRESALE_ORDER: presale_order,
        },
    }
    backup_path = OUT_DIR / f"backup_{stamp}.json"
    backup_path.write_text(json.dumps(backup, ensure_ascii=False, indent=2), encoding="utf-8")

    presale_fields = presale_line.get("fields") or {}
    magic_fields = magic_line.get("fields") or {}
    order_fields = presale_order.get("fields") or {}

    presale_note = (
        f"{readable_stamp} 库存修正：该预售记录为重复占用；用户后台仅成交一单，实际发货记录为 {REAL_SHIPPED_LINE}。"
        f"已取消本行扣库并释放批次 {FREED_BATCH_TEXT}，批次转给 {MAGIC_CAT_LINE}。"
    )
    magic_note = (
        f"{readable_stamp} 库存修正：使用 {PRESALE_LINE} 释放的批次 {FREED_BATCH_TEXT}；"
        f"原因：tbNick_e6u5z 预售单重复占用，实际成交发货为 {REAL_SHIPPED_LINE}。"
    )
    order_note = (
        f"{readable_stamp} 库存修正：该订单为重复预售记录，后台仅成交一单；"
        f"实际成交/发货保留在 {REAL_SHIPPED_LINE}，本订单改为订单取消。"
    )

    outbound_updates = [
        {
            "record_id": presale_line["record_id"],
            "fields": {
                "【填】库存处理状态": "已取消不扣库",
                "出库批次": [],
                "【填】售后备注": append_note(text_value(presale_fields.get("【填】售后备注")), presale_note),
                "【查】出库批次排查备注": presale_note,
            },
        },
        {
            "record_id": magic_line["record_id"],
            "fields": {
                "【填】库存处理状态": "已分拣",
                "出库批次": [FREED_BATCH_ID],
                "成本核算口径": "批次成本",
                "【填】售后备注": append_note(text_value(magic_fields.get("【填】售后备注")), magic_note),
                "【查】出库批次排查备注": magic_note,
            },
        },
    ]
    order_updates = [
        {
            "record_id": presale_order["record_id"],
            "fields": {
                "订单状态": "订单取消",
                "成本状态": "正常",
                "售后/排查备注": append_note(text_value(order_fields.get("售后/排查备注")), order_note),
            },
        }
    ]

    batch_update(OUTBOUND, outbound_updates)
    batch_update(ORDER, order_updates)

    result = {
        "backup": str(backup_path),
        "updated_outbound": [
            {
                "line": PRESALE_LINE,
                "action": "set 已取消不扣库 and clear 出库批次",
                "record_id": presale_line["record_id"],
            },
            {
                "line": MAGIC_CAT_LINE,
                "action": f"set 已分拣 and assign batch {FREED_BATCH_TEXT}",
                "record_id": magic_line["record_id"],
            },
        ],
        "updated_orders": [
            {
                "order": PRESALE_ORDER,
                "action": "set 订单取消 and 成本状态=正常",
                "record_id": presale_order["record_id"],
            }
        ],
    }
    result_path = OUT_DIR / f"result_{stamp}.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
