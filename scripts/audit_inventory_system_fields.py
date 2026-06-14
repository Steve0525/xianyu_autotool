import json

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
TABLES = {
    "入库明细/批次表": "tblVxO6jdNT9Q25Z",
    "出库明细表": "tblYdrsbDiXLrkhy",
    "订单表": "tblLu9VwlHhUGuMq",
    "库存台账/SKU表": "tblEuHjWUyEMAlmP",
}

TYPE_NAMES = {
    1: "文本",
    2: "数字",
    3: "单选",
    4: "多选",
    5: "日期",
    7: "复选框",
    11: "人员",
    13: "电话",
    15: "超链接",
    17: "附件",
    18: "关联记录",
    19: "查找引用/汇总",
    20: "公式",
    21: "双向关联",
    22: "地理位置",
    23: "群组",
    1003: "创建人",
    1004: "修改人",
    1005: "自动编号",
}


def classify(field):
    name = field.get("field_name", "")
    field_type = field.get("type")
    prop = field.get("property") or {}
    formula = prop.get("formula_expression") or prop.get("formula") or ""

    if name.startswith("【旧】") or name in {
        "商品名称",
        "商品名称（扫码）",
        "商品名称（手动）",
        "商品条码",
        "出库成本",
        "最终出库成本",
        "订单成本",
        "毛利润",
        "利润率",
        "商品利润",
        "累积出库数量",
    }:
        return "旧字段/历史兼容，建议隐藏"
    if name.startswith("【查】") or "异常" in name or "状态" in name and name not in {"订单状态", "SKU状态", "【填】库存处理状态"}:
        return "检查字段，建议保留在异常视图"
    if name.startswith("【算】") or field_type in {19, 20, 1005, 1003, 1004}:
        return "自动计算/查找，日常隐藏或只读"
    if name.startswith("【填】") or field_type in {1, 2, 3, 4, 5, 7, 11, 17, 18, 21}:
        return "手动/关键录入候选"
    if formula:
        return "自动计算/查找，日常隐藏或只读"
    return "未分类"


def non_empty_counts(table_id):
    counts = {}
    total = 0
    for record in all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/records?page_size=500"):
        total += 1
        for key, value in (record.get("fields") or {}).items():
            if value not in (None, "", []):
                counts[key] = counts.get(key, 0) + 1
    return total, counts


def main():
    report = {}
    for label, table_id in TABLES.items():
        fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields?page_size=100")
        total, counts = non_empty_counts(table_id)
        rows = []
        for field in fields:
            name = field.get("field_name", "")
            rows.append(
                {
                    "字段": name,
                    "类型": TYPE_NAMES.get(field.get("type"), field.get("type")),
                    "非空记录数": counts.get(name, 0),
                    "总记录数": total,
                    "建议分类": classify(field),
                }
            )
        report[label] = rows
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
