import json
import sys

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
TABLES = {
    "订单": "tblLu9VwlHhUGuMq",
    "出库": "tblYdrsbDiXLrkhy",
    "SKU": "tblEuHjWUyEMAlmP",
    "入库": "tblVxO6jdNT9Q25Z",
}
KEYWORDS = ("成本", "利润", "毛利", "售价", "价格", "单价", "总价", "批次", "SKU", "库存处理", "订单状态", "出库数量")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    result = {}
    for label, table_id in TABLES.items():
        rows = []
        fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields?page_size=100")
        for field in fields:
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
