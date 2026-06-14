import json
import sys
import time
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND = "tblYdrsbDiXLrkhy"
SKU = "tblEuHjWUyEMAlmP"
OUT_DIR = Path("data/feishu_backups/outbound_cost_profit_policy")


def field_by_name(fields, name):
    return next((field for field in fields if field.get("field_name") == name), None)


def require_field(fields, name):
    field = field_by_name(fields, name)
    if not field:
        raise RuntimeError(f"Missing field: {name}")
    return field


def formula_property(expression, formatter="0.00"):
    return {
        "formula_expression": expression,
        "formatter": formatter,
        "type": {
            "data_type": 2,
            "ui_type": "Number",
            "ui_property": {"formatter": formatter},
        },
    }


def update_formula(table_id, field, expression, formatter="0.00"):
    request_json(
        "PUT",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields/{field['field_id']}",
        body={
            "field_name": field["field_name"],
            "type": 20,
            "property": formula_property(expression, formatter),
        },
    )
    print(f"Updated formula: {field['field_name']}")
    time.sleep(1)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    sku_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU}/fields?page_size=100")

    backup = {"outbound_fields": outbound_fields, "sku_fields": sku_fields}
    backup_path = OUT_DIR / f"field_backup_before_outbound_cost_policy_{stamp}.json"
    backup_path.write_text(json.dumps(backup, ensure_ascii=False, indent=2), encoding="utf-8")

    out_qty = require_field(outbound_fields, "出库数量")
    out_sku_no = require_field(outbound_fields, "货品编号")
    out_batch = require_field(outbound_fields, "出库批次")
    batch_cost = require_field(outbound_fields, "批次实际单件成本")
    status = require_field(outbound_fields, "【填】库存处理状态")
    effective_qty = require_field(outbound_fields, "【算】有效扣减数量")
    estimated_cost = require_field(outbound_fields, "【算】预估出库成本")
    actual_cost = require_field(outbound_fields, "【算】实际出库成本")
    final_cost = require_field(outbound_fields, "最终出库成本")
    legacy_total_cost = require_field(outbound_fields, "出库实际总成本")
    sale_allocated = require_field(outbound_fields, "实际售价(分摊）")
    profit = require_field(outbound_fields, "商品利润")
    weight = require_field(outbound_fields, "分摊基数")

    sku_no = require_field(sku_fields, "货品编号(引）")
    sku_base_cost = require_field(sku_fields, "官方售价（元）")

    sku_cost_expr = (
        f"bitable::$table[{SKU}]"
        f".FILTER("
        f"CurrentValue.$column[{sku_no['field_id']}]=bitable::$table[{OUTBOUND}].$field[{out_sku_no['field_id']}]"
        f").$column[{sku_base_cost['field_id']}].LISTCOMBINE().SUM()"
    )

    excluded_statuses = ["已取消不扣库", "已退款取消", "已退回入库", "无需扣库"]
    excluded_expr = ",".join(
        f'bitable::$table[{OUTBOUND}].$field[{status["field_id"]}]="{item}"' for item in excluded_statuses
    )

    estimated_cost_expr = (
        f"IF(OR({excluded_expr}),0,"
        f"IF(NOT(ISBLANK(bitable::$table[{OUTBOUND}].$field[{out_batch['field_id']}]))"
        f",bitable::$table[{OUTBOUND}].$field[{out_qty['field_id']}]*bitable::$table[{OUTBOUND}].$field[{batch_cost['field_id']}]"
        f",bitable::$table[{OUTBOUND}].$field[{out_qty['field_id']}]*({sku_cost_expr})"
        f"))"
    )
    actual_cost_expr = (
        f"bitable::$table[{OUTBOUND}].$field[{effective_qty['field_id']}]"
        f"*bitable::$table[{OUTBOUND}].$field[{batch_cost['field_id']}]"
    )
    final_cost_expr = f"bitable::$table[{OUTBOUND}].$field[{estimated_cost['field_id']}]"
    weight_expr = (
        f"IF("
        f"bitable::$table[{OUTBOUND}].$field[{final_cost['field_id']}]>0,"
        f"bitable::$table[{OUTBOUND}].$field[{final_cost['field_id']}],"
        f"bitable::$table[{OUTBOUND}].$field[{out_qty['field_id']}]"
        f")"
    )
    profit_expr = (
        f"bitable::$table[{OUTBOUND}].$field[{sale_allocated['field_id']}]"
        f"-bitable::$table[{OUTBOUND}].$field[{final_cost['field_id']}]"
    )

    # Update dependency order from inputs to consumers.
    update_formula(OUTBOUND, estimated_cost, estimated_cost_expr, "0.00")
    update_formula(OUTBOUND, actual_cost, actual_cost_expr, "0.00")
    update_formula(OUTBOUND, final_cost, final_cost_expr, "0.00")
    update_formula(OUTBOUND, legacy_total_cost, final_cost_expr, "0.00")
    update_formula(OUTBOUND, weight, weight_expr, "0.00")
    update_formula(OUTBOUND, profit, profit_expr, "0.00")

    result = {
        "backup": str(backup_path),
        "updated": [
            "【算】预估出库成本",
            "【算】实际出库成本",
            "最终出库成本",
            "出库实际总成本",
            "分摊基数",
            "商品利润",
        ],
        "sku_base_cost_field": "官方售价（元）",
        "note": "批次成本优先；无批次/批次成本为空或0时，用SKU基准采购价估算；取消/退款/无需扣库计0。",
    }
    result_path = OUT_DIR / f"result_{stamp}.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
