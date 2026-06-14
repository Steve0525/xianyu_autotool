import json
import sys
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
SKU_TABLE_ID = "tblEuHjWUyEMAlmP"
INBOUND_TABLE_ID = "tblVxO6jdNT9Q25Z"
OUT_DIR = Path("data/feishu_backups/inventory_value_no_negative_shortage")


UPDATES = [
    {
        "table_id": INBOUND_TABLE_ID,
        "field_name": "【算】可售库存成本",
        "type": 20,
        "property": {
            "formatter": "0.00",
            "formula_expression": (
                "IF("
                "bitable::$table[tblVxO6jdNT9Q25Z].$field[fldBF6OtOs]>0,"
                "bitable::$table[tblVxO6jdNT9Q25Z].$field[fldBF6OtOs]*"
                "bitable::$table[tblVxO6jdNT9Q25Z].$field[fldxGdIylU],"
                "0)"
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
        "type": 20,
        "property": {
            "formatter": "0.00",
            "formula_expression": (
                "bitable::$table[tblVxO6jdNT9Q25Z]"
                ".FILTER(CurrentValue.$column[fldXPY7NE9]="
                "bitable::$table[tblEuHjWUyEMAlmP].$field[fldslgYqQj])"
                ".$column[fldXuMxtZP].LISTCOMBINE().SUM()"
            ),
            "type": {
                "data_type": 2,
                "ui_property": {"formatter": "0.00"},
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
    for update in UPDATES:
        table_id = update["table_id"]
        fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields?page_size=100")
        field = next((item for item in fields if item.get("field_name") == update["field_name"]), None)
        if not field:
            raise RuntimeError(f"找不到字段: table={table_id} field={update['field_name']}")
        backup[f"{table_id}:{update['field_name']}"] = field
        request_json(
            "PUT",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields/{field['field_id']}",
            body={
                "field_name": update["field_name"],
                "type": update["type"],
                "property": update["property"],
            },
        )
        updated.append({"table_id": table_id, "field_name": update["field_name"], "field_id": field["field_id"]})

    backup_path = OUT_DIR / f"formula_backup_before_no_negative_shortage_{stamp}.json"
    backup_path.write_text(json.dumps(backup, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"updated": updated, "backup": str(backup_path)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
