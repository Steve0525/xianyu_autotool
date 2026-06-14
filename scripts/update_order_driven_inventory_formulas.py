import json
import sys
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND_TABLE_ID = "tblYdrsbDiXLrkhy"
OUT_DIR = Path("data/feishu_backups/order_driven_inventory_status")


FIELDS_TO_UPDATE = {
    "【算】锁定数量": {
        "formatter": "0",
        "formula_expression": (
            "IF("
            "OR("
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldIG2pnxc]=\"已取消不扣库\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldIG2pnxc]=\"已退款取消\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldIG2pnxc]=\"已退回入库\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldIG2pnxc]=\"无需扣库\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"已取消\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"已退款\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"退款关闭\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"交易关闭\""
            "),0,"
            "IF("
            "OR("
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"已发货\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"确认签收\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"交易成功\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"已完成\""
            "),0,"
            "IF("
            "OR("
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"收到订单\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"待发货\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"待处理\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"已分拣\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldIG2pnxc]=\"预占库存\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldIG2pnxc]=\"已分拣\""
            "),"
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldh6bCVIu],0)))"
        ),
        "type": {"data_type": 2, "ui_property": {"formatter": "0"}, "ui_type": "Number"},
    },
    "【算】有效扣减数量": {
        "formatter": "0",
        "formula_expression": (
            "IF("
            "OR("
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldIG2pnxc]=\"已取消不扣库\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldIG2pnxc]=\"已退款取消\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldIG2pnxc]=\"已退回入库\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldIG2pnxc]=\"无需扣库\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"已取消\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"已退款\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"退款关闭\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"交易关闭\""
            "),0,"
            "IF("
            "OR("
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"已发货\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"确认签收\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"交易成功\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"已完成\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldIG2pnxc]=\"已发货扣库\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldIG2pnxc]=\"已完成\""
            "),"
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldh6bCVIu],0))"
        ),
        "type": {"data_type": 2, "ui_property": {"formatter": "0"}, "ui_type": "Number"},
    },
    "【算】预估出库成本": {
        "formatter": "0.00",
        "formula_expression": (
            "IF("
            "OR("
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldIG2pnxc]=\"已取消不扣库\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldIG2pnxc]=\"已退款取消\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldIG2pnxc]=\"已退回入库\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldIG2pnxc]=\"无需扣库\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"已取消\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"已退款\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"退款关闭\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"交易关闭\""
            "),0,"
            "IF("
            "NOT(ISBLANK(bitable::$table[tblYdrsbDiXLrkhy].$field[fld1ga2CWo])),"
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldh6bCVIu]*bitable::$table[tblYdrsbDiXLrkhy].$field[fldcJhoj5U],"
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldh6bCVIu]*("
            "bitable::$table[tblEuHjWUyEMAlmP].FILTER(CurrentValue.$column[fldbf2KRho]=bitable::$table[tblYdrsbDiXLrkhy].$field[fldxK8bQnb]).$column[fldbgSZb90].LISTCOMBINE().SUM()"
            ")))"
        ),
        "type": {"data_type": 2, "ui_property": {"formatter": "0.00"}, "ui_type": "Number"},
    },
    "批次异常提示": {
        "formatter": "",
        "formula_expression": (
            "IF("
            "AND("
            "ISBLANK(bitable::$table[tblYdrsbDiXLrkhy].$field[fld1ga2CWo]),"
            "NOT(OR("
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldIG2pnxc]=\"已取消不扣库\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldIG2pnxc]=\"已退款取消\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldIG2pnxc]=\"无需扣库\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"已取消\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"已退款\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"退款关闭\","
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fldstboRGs]=\"交易关闭\""
            "))"
            "),\"未选择出库批次\","
            "IF("
            "AND("
            "NOT(ISBLANK(bitable::$table[tblYdrsbDiXLrkhy].$field[fld1ga2CWo])),"
            "bitable::$table[tblYdrsbDiXLrkhy].$field[fld624c2yR]<>bitable::$table[tblYdrsbDiXLrkhy].$field[fldaZmWPiq]"
            "),\"商品名称与出库批次不一致\","
            "IF(bitable::$table[tblYdrsbDiXLrkhy].$field[fldRXRxKe0]<0,\"该批次已被超额出库\",\"正常\")))"
        ),
    },
}


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND_TABLE_ID}/fields?page_size=100")
    by_name = {field["field_name"]: field for field in fields}
    missing = [name for name in FIELDS_TO_UPDATE if name not in by_name]
    if missing:
        raise RuntimeError(f"找不到字段: {missing}")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    backup_path = OUT_DIR / f"formula_backup_before_order_driven_{stamp}.json"
    backup = {name: by_name[name] for name in FIELDS_TO_UPDATE}
    backup_path.write_text(json.dumps(backup, ensure_ascii=False, indent=2), encoding="utf-8")

    updated = []
    for name, property_value in FIELDS_TO_UPDATE.items():
        field_id = by_name[name]["field_id"]
        body = {"field_name": name, "type": 20, "property": property_value}
        request_json(
            "PUT",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND_TABLE_ID}/fields/{field_id}",
            body=body,
        )
        updated.append({"field_name": name, "field_id": field_id})

    print(json.dumps({"updated": updated, "backup": str(backup_path)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
