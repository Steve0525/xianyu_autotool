import json
import sys
from pathlib import Path


BACKUP_PATH = Path("data/feishu_backups/feishu_backup_20260521_012220.json")
TABLES = {"订单": "tblLu9VwlHhUGuMq", "出库": "tblYdrsbDiXLrkhy", "SKU": "tblEuHjWUyEMAlmP"}
KEYWORDS = ("成本", "利润", "毛利", "售价", "价格", "单价", "总价", "订单成本", "实际售价", "出库实际总成本")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    data = json.loads(BACKUP_PATH.read_text(encoding="utf-8"))
    result = {}
    for label, table_id in TABLES.items():
        table = next(item for item in data["tables"] if item["table"]["table_id"] == table_id)
        rows = []
        for field in table["fields"]:
            name = field.get("field_name", "")
            if not any(keyword in name for keyword in KEYWORDS):
                continue
            prop = field.get("property") or {}
            rows.append(
                {
                    "字段": name,
                    "field_id": field.get("field_id"),
                    "type": field.get("type"),
                    "ui_type": field.get("ui_type"),
                    "target_table": prop.get("target_table") or (prop.get("filter_info") or {}).get("target_table") or "",
                    "target_field": prop.get("target_field") or "",
                    "formula": prop.get("formula_expression") or prop.get("formula") or "",
                    "property": prop,
                }
            )
        result[label] = rows
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
