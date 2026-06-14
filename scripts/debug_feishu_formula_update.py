import json
import sys

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND = "tblYdrsbDiXLrkhy"
SKU = "tblEuHjWUyEMAlmP"


def field_by_name(fields, name):
    return next((field for field in fields if field.get("field_name") == name), None)


def prop(expr):
    return {
        "formula_expression": expr,
        "formatter": "0.00",
        "type": {"data_type": 2, "ui_type": "Number", "ui_property": {"formatter": "0.00"}},
    }


def main():
    outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    sku = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU}/fields?page_size=100")
    f = field_by_name(outbound, "【算】预估出库成本")
    out_qty = field_by_name(outbound, "出库数量")
    out_sku_no = field_by_name(outbound, "货品编号")
    sku_no = field_by_name(sku, "货品编号(引）")
    sku_cost = field_by_name(sku, "官方售价（元）")
    tests = [
        (
            "sku_lookup_only",
            f"bitable::$table[{SKU}].FILTER(CurrentValue.$column[{sku_no['field_id']}]=bitable::$table[{OUTBOUND}].$field[{out_sku_no['field_id']}]).$column[{sku_cost['field_id']}].LISTCOMBINE().SUM()",
        ),
        (
            "qty_times_sku_lookup",
            f"bitable::$table[{OUTBOUND}].$field[{out_qty['field_id']}]*bitable::$table[{SKU}].FILTER(CurrentValue.$column[{sku_no['field_id']}]=bitable::$table[{OUTBOUND}].$field[{out_sku_no['field_id']}]).$column[{sku_cost['field_id']}].LISTCOMBINE().SUM()",
        ),
    ]
    for name, expr in tests:
        try:
            request_json(
                "PUT",
                f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields/{f['field_id']}",
                body={"field_name": f["field_name"], "type": 20, "property": prop(expr)},
            )
            print(json.dumps({"ok": name, "expr": expr}, ensure_ascii=False))
        except Exception as exc:
            print(json.dumps({"failed": name, "error": str(exc), "expr": expr}, ensure_ascii=False))


if __name__ == "__main__":
    main()
