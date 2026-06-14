import json
import sys
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
SKU_TABLE_ID = "tblEuHjWUyEMAlmP"
INBOUND_TABLE_ID = "tblVxO6jdNT9Q25Z"
OUT_DIR = Path("data/feishu_backups/inventory_value_and_demand_status")


FORMULAS = [
    {
        "table_id": INBOUND_TABLE_ID,
        "field_name": "【算】可售库存成本",
        "property": {
            "formatter": "0.00",
            "formula_expression": (
                "bitable::$table[tblVxO6jdNT9Q25Z].$field[fldBF6OtOs]*"
                "bitable::$table[tblVxO6jdNT9Q25Z].$field[fldxGdIylU]"
            ),
            "type": {
                "data_type": 2,
                "ui_property": {"formatter": "0.00"},
                "ui_type": "Number",
            },
        },
    },
    {
        "table_id": SKU_TABLE_ID,
        "field_name": "库存总价值",
        "property": {
            "formatter": "0.00",
            "formula_expression": (
                "IF("
                "bitable::$table[tblEuHjWUyEMAlmP].$field[fldl7mD3iL]<0,"
                "bitable::$table[tblEuHjWUyEMAlmP].$field[fldl7mD3iL]*"
                "bitable::$table[tblEuHjWUyEMAlmP].$field[fldbgSZb90],"
                "bitable::$table[tblVxO6jdNT9Q25Z]"
                ".FILTER(CurrentValue.$column[fldXPY7NE9]="
                "bitable::$table[tblEuHjWUyEMAlmP].$field[fldslgYqQj])"
                ".$column[fldXuMxtZP].LISTCOMBINE().SUM()"
                ")"
            ),
            "type": {
                "data_type": 2,
                "ui_property": {"formatter": "0.00"},
                "ui_type": "Number",
            },
        },
    },
    {
        "table_id": SKU_TABLE_ID,
        "field_name": "需求占用数量",
        "property": {
            "formatter": "0",
            "formula_expression": (
                "bitable::$table[tblYdrsbDiXLrkhy]"
                ".FILTER("
                "CurrentValue.$column[fld624c2yR]="
                "bitable::$table[tblEuHjWUyEMAlmP].$field[fldslgYqQj]"
                "&&NOT(OR("
                "CurrentValue.$column[fldIG2pnxc]=\"已取消不扣库\","
                "CurrentValue.$column[fldIG2pnxc]=\"已退款取消\","
                "CurrentValue.$column[fldIG2pnxc]=\"已退回入库\","
                "CurrentValue.$column[fldIG2pnxc]=\"无需扣库\","
                "CurrentValue.$column[fldstboRGs]=\"已取消\","
                "CurrentValue.$column[fldstboRGs]=\"已退款\","
                "CurrentValue.$column[fldstboRGs]=\"退款关闭\","
                "CurrentValue.$column[fldstboRGs]=\"交易关闭\""
                "))"
                ")"
                ".$column[fldh6bCVIu].LISTCOMBINE().SUM()"
            ),
            "type": {
                "data_type": 2,
                "ui_property": {"formatter": "0"},
                "ui_type": "Number",
            },
        },
    },
]


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    backup = {}
    updated = []
    fields_by_table = {}

    for item in FORMULAS:
        table_id = item["table_id"]
        if table_id not in fields_by_table:
            fields_by_table[table_id] = all_pages(
                f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields?page_size=100"
            )
        field = next((f for f in fields_by_table[table_id] if f.get("field_name") == item["field_name"]), None)
        if not field:
            raise RuntimeError(f"找不到字段: {table_id} {item['field_name']}")
        backup[f"{table_id}:{item['field_name']}"] = field
        request_json(
            "PUT",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields/{field['field_id']}",
            body={"field_name": item["field_name"], "type": 20, "property": item["property"]},
        )
        updated.append({"table_id": table_id, "field_name": item["field_name"], "field_id": field["field_id"]})

    backup_path = OUT_DIR / f"backup_before_restore_and_demand_status_{stamp}.json"
    backup_path.write_text(json.dumps(backup, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"updated": updated, "backup": str(backup_path)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
