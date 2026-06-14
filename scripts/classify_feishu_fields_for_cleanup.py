import csv
import json
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqYslc20oGnSe".replace("sWqY", "sWq")
TABLES = {
    "采购记录": "tblK0TfcMIFvA9s9",
    "入库明细": "tblVxO6jdNT9Q25Z",
    "出库明细": "tblYdrsbDiXLrkhy",
    "订单表": "tblLu9VwlHhUGuMq",
    "SKU表": "tblEuHjWUyEMAlmP",
}
OUT_DIR = Path("data/feishu_backups/field_cleanup_review")


def formula_text(field):
    prop = field.get("property") or {}
    return prop.get("formula_expression") or prop.get("formula") or ""


def classify(table, name, field_type, ui_type):
    daily = "日常必用"
    auto = "自动计算保留"
    audit = "排查保留"
    legacy = "历史兼容保留"
    hide = "建议隐藏"
    review = "待确认"

    if table == "采购记录":
        if name in {"编号", "活动/快闪店名称", "采购日期", "小票", "商品总数", "采购金额", "货品成本", "其他成本", "备注", "库存入库管理"}:
            return daily, "采购录入和入库关联需要"
        if name in {"采购商品数", "当日采购总额"}:
            return auto, "采购汇总/核对用"
        if name in {"AI商品总数", "AI采购金额"}:
            return hide, "AI识别中间值，人工核对后日常不必显示"
        return review, "采购表未归类字段"

    if table == "入库明细":
        if name in {"入库ID", "标准SKU（数据清洗用）", "标准商品名称", "入库数量", "实际单件成本", "成本处理方式", "批次备注", "关联采购记录", "入库日期"}:
            return daily, "入库批次核心字段"
        if name in {"活动/快闪店名称_", "角色_", "货品编号_", "所属IP", "入库照片", "商家售价"}:
            return auto, "由SKU/采购带出的参考信息，建议在详情或核对视图保留"
        if name in {"进货总价", "【算】已出库数量", "【算】已锁定数量", "【算】可售剩余数量", "批次显示名"}:
            return auto, "库存批次扣减和展示依赖"
        if name in {"【查】库存异常提示"}:
            return audit, "库存负数/超扣检查"
        if name in {"货品名称_"}:
            return legacy, "旧入库商品名/迁移参考，不建议删除，可隐藏"
        if name in {"是否为新增货品"}:
            return hide, "迁移/录入辅助字段，日常流程不依赖"
        if name in {"入库责任人", "创建日期", "创建时间"}:
            return hide, "系统审计信息，可保留但日常视图隐藏"
        return review, "入库表未归类字段"

    if table == "出库明细":
        if name in {"订单明细编号", "订单表", "商品名称（手动）", "商品名称（扫码）", "商品条码", "出库数量", "出库日期", "出库批次", "【填】库存处理状态"}:
            return daily, "出库录入和库存扣减核心字段"
        if name in {"商品名称", "角色", "活动/快闪店名称", "客户名称", "订单状态", "货品编号"}:
            return auto, "从订单/SKU/批次带出的日常参考"
        if name in {"批次实际单件成本", "批次剩余数量", "批次标准SKU", "批次可用数量（含本行）", "分摊基数", "实际售价(分摊）", "商品利润", "最终出库成本", "【算】锁定数量", "【算】有效扣减数量", "【算】预估出库成本", "【算】实际出库成本", "出库成本"}:
            return auto, "成本、利润、扣库核心计算依赖"
        if name in {"批次异常提示", "批次SKU一致性", "【算】批次可售剩余数量", "【查】出库批次排查备注"}:
            return audit, "出库批次和SKU一致性排查"
        if name in {"出库标准SKU_ID", "批次标准SKU_ID"}:
            return audit, "公式比较用桥接字段，建议隐藏但暂不删除"
        if name in {"成本核算口径"}:
            return daily, "批次成本/旧成本/无需追溯的人工口径"
        if name in {"出库实际总成本"}:
            return legacy, "旧成本字段或兼容统计字段，建议隐藏，确认无引用后再删除"
        if name in {"父记录 2", "父记录 3"}:
            return hide, "拆分记录生成的辅助关联字段，建议隐藏；确认拆分追踪不再需要后再删"
        if name in {"出库责任人"}:
            return hide, "系统审计信息，可保留但日常视图隐藏"
        return review, "出库表未归类字段"

    if table == "订单表":
        if name in {"订单编号", "订单状态", "订单详情截图", "客户名称", "地址", "AI售价", "运费", "其他费用", "下单日期", "发货日期"}:
            return daily, "订单录入/履约核心字段"
        if name in {"子订单编号", "活动/快闪店名称", "售价", "订单成本", "毛利润", "利润率", "下单月份", "分摊基数汇总", "【算】订单实际总成本", "【算】订单预估总成本", "【算】订单实际利润"}:
            return auto, "订单汇总、成本、利润核心计算"
        if name in {"成本状态"}:
            return audit, "订单成本完整性检查"
        if name in {"订单总成本（批次）", "订单利润（批次）"}:
            return legacy, "旧批次利润口径字段，建议隐藏，确认不用后再删"
        if name in {"地址-AI识别", "负责人销售记录"}:
            return hide, "AI/导入辅助信息，日常不必显示"
        if name in {"销售人员", "最后更新时间"}:
            return hide, "系统审计信息，可隐藏"
        return review, "订单表未归类字段"

    if table == "SKU表":
        if name in {"货品名称", "活动/快闪店名称", "角色", "官方售价（元）", "货品照片", "货品类型", "分类", "所属IP", "备注", "商品条码", "SKU状态", "合并至SKU", "合并备注"}:
            return daily, "SKU主数据和合并管理核心字段"
        if name in {"货品编号(引）", "累积入库数量", "需求占用数量", "剩余库存", "库存总价值", "库存进货总价", "库存出库总价值"}:
            return auto, "库存台账和补货判断核心计算"
        if name in {"货品编号（原）"}:
            return legacy, "历史编号/主键，不建议删除"
        if name in {"创建时间"}:
            return hide, "系统审计信息，可隐藏"
        return review, "SKU表未归类字段"

    return review, "未知表"


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rows = []
    summary = {}
    for table, table_id in TABLES.items():
        fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields?page_size=100")
        summary[table] = {}
        for index, field in enumerate(fields, start=1):
            name = field.get("field_name", "")
            category, reason = classify(table, name, field.get("type"), field.get("ui_type"))
            summary[table][category] = summary[table].get(category, 0) + 1
            prop = field.get("property") or {}
            rows.append(
                {
                    "表": table,
                    "表ID": table_id,
                    "字段顺序": index,
                    "字段名": name,
                    "字段类型": field.get("type"),
                    "UI类型": field.get("ui_type"),
                    "建议标记": category,
                    "建议动作": "保留并显示" if category == "日常必用" else ("保留但可隐藏" if category in {"自动计算保留", "排查保留", "历史兼容保留"} else "优先隐藏，确认无引用后再考虑删除"),
                    "原因": reason,
                    "公式": formula_text(field),
                    "关联目标表": prop.get("target_table") or (prop.get("filter_info") or {}).get("target_table") or "",
                    "关联目标字段": prop.get("target_field") or "",
                }
            )

    csv_path = OUT_DIR / "field_cleanup_classification.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    md_lines = ["# 字段去留标记建议", ""]
    for table in TABLES:
        md_lines.append(f"## {table}")
        table_rows = [row for row in rows if row["表"] == table]
        for category in ["日常必用", "自动计算保留", "排查保留", "历史兼容保留", "建议隐藏", "待确认"]:
            names = [row["字段名"] for row in table_rows if row["建议标记"] == category]
            if names:
                md_lines.append(f"- {category}：{', '.join(names)}")
        md_lines.append("")
    md_path = OUT_DIR / "field_cleanup_classification.md"
    md_path.write_text("\n".join(md_lines), encoding="utf-8")

    result = {
        "summary": summary,
        "csv": str(csv_path),
        "markdown": str(md_path),
    }
    (OUT_DIR / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
