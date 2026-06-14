import csv
import json
import os
import re
from collections import defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
BACKUP_PATH = Path("data/feishu_backups/feishu_backup_20260521_012220.json")
OUTBOUND = "tblYdrsbDiXLrkhy"
INBOUND = "tblVxO6jdNT9Q25Z"
SKU = "tblEuHjWUyEMAlmP"
ORDER = "tblLu9VwlHhUGuMq"
OUT_DIR = Path(os.environ.get("LEGACY_AUDIT_OUT_DIR", "data/feishu_backups/legacy_cost_batch_audit"))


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


def number_value(value):
    if value in (None, ""):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, list):
        if len(value) == 1:
            return number_value(value[0])
        return sum(number_value(item) for item in value)
    if isinstance(value, dict):
        for key in ("value", "number", "text"):
            if key in value:
                return number_value(value[key])
    try:
        return float(str(value).replace(",", "").strip())
    except ValueError:
        return 0.0


def link_ids(value):
    ids = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                ids.extend(item.get("record_ids") or [])
    elif isinstance(value, dict):
        ids.extend(value.get("record_ids") or [])
    return ids


def base_line_no(value):
    return re.sub(r"-拆\d+$", "", text_value(value))


def option_maps(fields):
    maps = {}
    for field in fields:
        name = field.get("field_name")
        options = (field.get("property") or {}).get("options") or []
        mapping = {}
        for option in options:
            oid = option.get("id")
            oname = option.get("name")
            if oid and oname:
                mapping[oid] = oname
                mapping[oid.lower()] = oname
        if name and mapping:
            maps[name] = mapping
    return maps


def field_text(record, field_name, maps):
    raw = (record.get("fields") or {}).get(field_name)
    fmap = maps.get(field_name) or {}
    if isinstance(raw, list):
        return " ".join(field_text({"fields": {field_name: item}}, field_name, maps) for item in raw).strip()
    text = text_value(raw)
    return fmap.get(text, fmap.get(text.lower(), text)).strip()


def load_backup_table(table_id):
    data = json.loads(BACKUP_PATH.read_text(encoding="utf-8"))
    return next(item for item in data["tables"] if item["table"]["table_id"] == table_id)


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row.keys()}) or ["empty"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def norm_cost(value):
    return round(float(value or 0), 4)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    backup_outbound = load_backup_table(OUTBOUND)["records"]
    legacy_by_line = {}
    for record in backup_outbound:
        fields = record.get("fields") or {}
        line_no = text_value(fields.get("订单明细编号"))
        qty = number_value(fields.get("出库数量"))
        total_cost = number_value(fields.get("出库总价"))
        unit_cost = total_cost / qty if qty else number_value(fields.get("单价"))
        legacy_by_line[line_no] = {
            "旧订单明细编号": line_no,
            "旧商品名称": text_value(fields.get("商品名称")) or text_value(fields.get("商品名称（手动）")),
            "旧出库数量": qty,
            "旧出库总价": total_cost,
            "旧单位成本": unit_cost,
            "旧商品利润": number_value(fields.get("商品利润")),
            "旧实际售价分摊": number_value(fields.get("实际售价(分摊）")),
        }

    inbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500")
    outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    sku = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU}/records?page_size=500")
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    order_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/fields?page_size=100")
    maps = option_maps(outbound_fields)
    order_maps = option_maps(order_fields)
    if "订单状态" in order_maps:
        maps["订单状态"] = order_maps["订单状态"]

    sku_price = {record["record_id"]: number_value((record.get("fields") or {}).get("官方售价（元）")) for record in sku}

    inbound_by_id = {}
    batches_by_sku_cost = defaultdict(list)
    batches_by_sku = defaultdict(list)
    for record in inbound:
        fields = record.get("fields") or {}
        sku_ids = link_ids(fields.get("标准SKU（数据清洗用）"))
        sku_id = sku_ids[0] if sku_ids else ""
        cost = number_value(fields.get("实际单件成本"))
        qty = number_value(fields.get("入库数量"))
        batch = {
            "入库record_id": record["record_id"],
            "入库ID": text_value(fields.get("入库ID")),
            "标准SKU_ID": sku_id,
            "标准商品名称": text_value(fields.get("标准商品名称")),
            "入库数量": qty,
            "实际单件成本": cost,
            "成本处理方式": field_text(record, "成本处理方式", {}),
            "批次备注": text_value(fields.get("批次备注")),
        }
        inbound_by_id[record["record_id"]] = batch
        if sku_id:
            batches_by_sku_cost[(sku_id, norm_cost(cost))].append(batch)
            batches_by_sku[sku_id].append(batch)

    audit_rows = []
    base_group = defaultdict(lambda: defaultdict(float))
    exact_rows = []
    mismatch_rows = []
    no_legacy_rows = []
    no_current_cost_rows = []

    for record in outbound:
        fields = record.get("fields") or {}
        line_no = text_value(fields.get("订单明细编号"))
        base_no = base_line_no(line_no)
        legacy = legacy_by_line.get(base_no)
        qty = number_value(fields.get("出库数量"))
        sku_id = text_value(fields.get("出库标准SKU_ID"))
        batch_ids = link_ids(fields.get("出库批次"))
        batch_id = batch_ids[0] if batch_ids else ""
        batch = inbound_by_id.get(batch_id, {})
        current_unit_cost = number_value(fields.get("批次实际单件成本")) if batch_id else sku_price.get(sku_id, 0.0)
        current_total_cost = qty * current_unit_cost
        legacy_unit_cost = legacy["旧单位成本"] if legacy else None
        legacy_total_cost_for_row = qty * legacy_unit_cost if legacy else None
        delta = current_total_cost - legacy_total_cost_for_row if legacy else None
        exact_cost_batches = []
        if legacy and sku_id:
            exact_cost_batches = batches_by_sku_cost.get((sku_id, norm_cost(legacy_unit_cost)), [])
        same_sku_costs = sorted({norm_cost(item["实际单件成本"]) for item in batches_by_sku.get(sku_id, [])})
        if not legacy:
            category = "当前新增/旧备份无对应"
        elif abs(delta) < 0.01:
            category = "成本一致"
        elif batch_id and exact_cost_batches:
            category = "当前批次成本不一致；存在同SKU同旧成本批次"
        elif not batch_id and sku_price.get(sku_id, 0.0) and abs(sku_price.get(sku_id, 0.0) - legacy_unit_cost) < 0.01:
            category = "无批次但SKU基准成本可还原"
        elif not batch_id:
            category = "无批次且SKU基准成本不等于旧成本"
        elif not exact_cost_batches:
            category = "同SKU无旧成本批次"
        else:
            category = "待人工确认"

        row = {
            "分类": category,
            "record_id": record["record_id"],
            "订单明细编号": line_no,
            "父订单明细编号": base_no,
            "订单编号": text_value(fields.get("订单表")),
            "订单状态": field_text(record, "订单状态", maps),
            "库存处理状态": field_text(record, "【填】库存处理状态", maps),
            "商品名称": text_value(fields.get("商品名称")) or text_value(fields.get("商品名称（手动）")),
            "出库数量": qty,
            "出库标准SKU_ID": sku_id,
            "当前出库批次": batch_id,
            "当前入库ID": batch.get("入库ID", ""),
            "当前批次成本": current_unit_cost,
            "当前行成本": current_total_cost,
            "旧单位成本": legacy_unit_cost if legacy else "",
            "按旧单位成本折算本行成本": legacy_total_cost_for_row if legacy else "",
            "成本差异_当前减旧": delta if legacy else "",
            "旧原始数量": legacy["旧出库数量"] if legacy else "",
            "旧原始总成本": legacy["旧出库总价"] if legacy else "",
            "同SKU同旧成本候选批次数": len(exact_cost_batches),
            "同SKU同旧成本候选入库ID": " / ".join(item["入库ID"] for item in exact_cost_batches[:10]),
            "同SKU现有成本集合": " / ".join(str(cost) for cost in same_sku_costs[:20]),
            "SKU基准价": sku_price.get(sku_id, 0.0),
        }
        audit_rows.append(row)
        if category == "成本一致":
            exact_rows.append(row)
        elif not legacy:
            no_legacy_rows.append(row)
        else:
            mismatch_rows.append(row)
            if current_unit_cost <= 0:
                no_current_cost_rows.append(row)

        if legacy:
            group = base_group[base_no]
            group["当前成本合计"] += current_total_cost
            group["旧成本折算合计"] += legacy_total_cost_for_row
            group["当前数量合计"] += qty
            group["旧原始数量"] = legacy["旧出库数量"]
            group["旧原始总成本"] = legacy["旧出库总价"]
            group["旧单位成本"] = legacy_unit_cost
            group["行数"] += 1
            group["不一致行数"] += 0 if abs(delta) < 0.01 else 1

    base_rows = []
    for base_no, values in base_group.items():
        row = {"父订单明细编号": base_no, **values}
        row["成本差异_当前减旧"] = row["当前成本合计"] - row["旧成本折算合计"]
        row["数量差异_当前减旧"] = row["当前数量合计"] - row["旧原始数量"]
        base_rows.append(row)

    write_csv(OUT_DIR / "legacy_cost_vs_current_batches_all.csv", audit_rows)
    write_csv(OUT_DIR / "legacy_cost_mismatches.csv", mismatch_rows)
    write_csv(OUT_DIR / "legacy_cost_exact.csv", exact_rows)
    write_csv(OUT_DIR / "current_rows_without_legacy.csv", no_legacy_rows)
    write_csv(OUT_DIR / "legacy_cost_base_line_summary.csv", base_rows)
    write_csv(OUT_DIR / "legacy_cost_no_current_cost.csv", no_current_cost_rows)

    category_counts = defaultdict(int)
    for row in audit_rows:
        category_counts[row["分类"]] += 1
    base_mismatch = [row for row in base_rows if abs(row["成本差异_当前减旧"]) >= 0.01 or abs(row["数量差异_当前减旧"]) >= 0.01]
    summary = {
        "total_current_outbound_rows": len(outbound),
        "matched_legacy_rows": len(audit_rows) - len(no_legacy_rows),
        "current_rows_without_legacy": len(no_legacy_rows),
        "exact_rows": len(exact_rows),
        "mismatch_rows": len(mismatch_rows),
        "base_line_groups": len(base_rows),
        "base_line_mismatch_groups": len(base_mismatch),
        "category_counts": dict(sorted(category_counts.items())),
        "files": {
            "all": str(OUT_DIR / "legacy_cost_vs_current_batches_all.csv"),
            "mismatch": str(OUT_DIR / "legacy_cost_mismatches.csv"),
            "base_summary": str(OUT_DIR / "legacy_cost_base_line_summary.csv"),
            "no_legacy": str(OUT_DIR / "current_rows_without_legacy.csv"),
            "no_current_cost": str(OUT_DIR / "legacy_cost_no_current_cost.csv"),
        },
    }
    (OUT_DIR / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
