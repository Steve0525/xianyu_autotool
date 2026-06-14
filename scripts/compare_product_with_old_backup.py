import csv
import json
import re
import sys
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
BACKUP_PATH = Path("data/feishu_backups/feishu_backup_20260521_012220.json")
OUTBOUND = "tblYdrsbDiXLrkhy"
INBOUND = "tblVxO6jdNT9Q25Z"
SKU = "tblEuHjWUyEMAlmP"
ORDERS = "tblLu9VwlHhUGuMq"
OUT_DIR = Path("data/feishu_backups/product_old_compare")


def text_value(value):
    if value is None:
        return ""
    if isinstance(value, list):
        return " ".join(text_value(item) for item in value).strip()
    if isinstance(value, dict):
        for key in ("text", "name", "value", "number"):
            if key in value:
                return text_value(value[key])
        if "record_ids" in value:
            return " ".join(value.get("record_ids") or [])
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


def first_existing(fields, names):
    for name in names:
        if name in fields:
            return fields.get(name)
    return None


def contains(fields, query):
    return query in " ".join(text_value(value) for value in fields.values())


def load_backup_table(table_id):
    data = json.loads(BACKUP_PATH.read_text(encoding="utf-8"))
    for item in data["tables"]:
        if item["table"]["table_id"] == table_id:
            return item
    raise KeyError(table_id)


def option_maps(fields):
    maps = {}
    for field in fields:
        name = field.get("field_name")
        opts = (field.get("property") or {}).get("options") or []
        if not name or not opts:
            continue
        maps[name] = {}
        for opt in opts:
            oid = opt.get("id")
            oname = opt.get("name")
            if oid and oname:
                maps[name][oid] = oname
                maps[name][oid.lower()] = oname
    return maps


def field_text(fields, name, maps):
    raw = fields.get(name)
    if isinstance(raw, list):
        return " ".join(field_text({name: item}, name, maps) for item in raw).strip()
    text = text_value(raw)
    fmap = maps.get(name) or {}
    return fmap.get(text, fmap.get(text.lower(), text))


def safe_name(value):
    return re.sub(r"[^0-9A-Za-z\u4e00-\u9fff._-]+", "_", value)[:80] or "trace"


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row.keys()}) or ["empty"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def row_from_outbound(record, maps, source):
    fields = record.get("fields") or {}
    qty = number_value(first_existing(fields, ("出库数量", "【填】出库数量", "数量")))
    status = field_text(fields, "【填】库存处理状态", maps) or field_text(fields, "库存处理状态", maps)
    locked = number_value(first_existing(fields, ("【算】锁定数量", "锁定数量")))
    deducted = number_value(first_existing(fields, ("【算】有效扣减数量", "有效扣减数量")))
    if source == "current":
        if locked == 0 and status in {"预占库存", "已分拣"}:
            locked = qty
        if deducted == 0 and status in {"已发货扣库", "已完成"}:
            deducted = qty
    return {
        "来源": source,
        "record_id": record["record_id"],
        "订单明细编号": text_value(first_existing(fields, ("订单明细编号", "出库明细编号", "编号"))),
        "订单编号": text_value(first_existing(fields, ("订单表", "订单", "订单编号"))),
        "客户名称": text_value(first_existing(fields, ("客户名称", "客户", "买家昵称"))),
        "订单状态": field_text(fields, "订单状态", maps) or field_text(fields, "状态", maps),
        "商品名称": text_value(first_existing(fields, ("商品名称", "商品名称（手动）", "标准商品名称"))),
        "出库数量": qty,
        "库存处理状态": status,
        "锁定数量": locked,
        "有效扣减数量": deducted,
        "占用数量": locked + deducted,
        "出库批次": " / ".join(link_ids(first_existing(fields, ("出库批次", "【填】出库批次")))),
        "出库总价/最终成本": number_value(first_existing(fields, ("出库总价", "最终出库成本", "出库成本"))),
        "批次异常提示": text_value(first_existing(fields, ("批次异常提示", "【查】批次异常提示"))),
        "排查备注": text_value(first_existing(fields, ("【查】出库批次排查备注", "出库批次排查备注"))),
    }


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2:
        raise SystemExit("Usage: python scripts/compare_product_with_old_backup.py <商品名>")
    query = sys.argv[1]
    slug = safe_name(query)

    current_sku = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU}/records?page_size=500")
    current_inbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500")
    current_outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    current_outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    current_order_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDERS}/fields?page_size=100")
    current_maps = option_maps(current_outbound_fields)
    current_maps.update(option_maps(current_order_fields))

    old_outbound_item = load_backup_table(OUTBOUND)
    old_sku_item = load_backup_table(SKU)
    old_inbound_item = load_backup_table(INBOUND)
    old_maps = option_maps(old_outbound_item.get("fields") or [])

    current_sku_rows = []
    sku_ids = set()
    for record in current_sku:
        fields = record.get("fields") or {}
        if contains(fields, query):
            sku_ids.add(record["record_id"])
            current_sku_rows.append(
                {
                    "record_id": record["record_id"],
                    "货品名称": text_value(first_existing(fields, ("货品名称", "商品名称"))),
                    "SKU状态": text_value(fields.get("SKU状态")),
                    "合并至SKU": text_value(fields.get("合并至SKU")),
                    "累积入库数量": number_value(fields.get("累积入库数量")),
                    "需求占用数量": number_value(fields.get("需求占用数量")),
                    "剩余库存": number_value(fields.get("剩余库存")),
                    "官方售价（元）": number_value(fields.get("官方售价（元）")),
                }
            )

    old_sku_rows = []
    for record in old_sku_item["records"]:
        fields = record.get("fields") or {}
        if contains(fields, query):
            old_sku_rows.append(
                {
                    "record_id": record["record_id"],
                    "货品名称": text_value(first_existing(fields, ("货品名称", "商品名称"))),
                    "累积入库数量": number_value(fields.get("累积入库数量")),
                    "需求占用数量": number_value(fields.get("需求占用数量")),
                    "剩余库存": number_value(fields.get("剩余库存")),
                    "官方售价（元）": number_value(fields.get("官方售价（元）")),
                }
            )

    old_out_rows = [row_from_outbound(r, old_maps, "old") for r in old_outbound_item["records"] if contains(r.get("fields") or {}, query)]

    current_out_rows = []
    for record in current_outbound:
        fields = record.get("fields") or {}
        linked_batches = link_ids(first_existing(fields, ("出库批次", "【填】出库批次")))
        sku_id_text = text_value(first_existing(fields, ("出库标准SKU_ID", "标准SKU_ID", "SKU_id")))
        if contains(fields, query) or any(sku_id in sku_id_text for sku_id in sku_ids):
            current_out_rows.append(row_from_outbound(record, current_maps, "current"))

    current_in_rows = []
    for record in current_inbound:
        fields = record.get("fields") or {}
        linked_skus = []
        for name in ("标准SKU", "【填】标准SKU", "标准SKU（数据清洗用）"):
            linked_skus.extend(link_ids(fields.get(name)))
        if contains(fields, query) or bool(sku_ids.intersection(linked_skus)):
            current_in_rows.append(
                {
                    "来源": "current",
                    "record_id": record["record_id"],
                    "入库ID": text_value(first_existing(fields, ("入库ID", "编号"))),
                    "商品名称": text_value(first_existing(fields, ("标准商品名称", "商品名称"))),
                    "标准SKU": " / ".join(linked_skus),
                    "入库数量": number_value(first_existing(fields, ("入库数量", "【填】入库数量"))),
                    "已出库数量": number_value(first_existing(fields, ("【算】已出库数量", "已出库数量"))),
                    "已锁定数量": number_value(first_existing(fields, ("【算】已锁定数量", "已锁定数量"))),
                    "可售剩余数量": number_value(first_existing(fields, ("【算】可售剩余数量", "可售剩余数量"))),
                    "实际单件成本": number_value(first_existing(fields, ("实际单件成本", "【填】实际单件成本"))),
                    "批次备注": text_value(first_existing(fields, ("批次备注", "【填】批次备注", "备注"))),
                }
            )

    old_by_line = {row["订单明细编号"]: row for row in old_out_rows if row["订单明细编号"]}
    cur_by_line = {row["订单明细编号"]: row for row in current_out_rows if row["订单明细编号"]}
    compare_rows = []
    for line_no in sorted(set(old_by_line) | set(cur_by_line)):
        old = old_by_line.get(line_no, {})
        cur = cur_by_line.get(line_no, {})
        compare_rows.append(
            {
                "订单明细编号": line_no,
                "旧表存在": "是" if old else "否",
                "新表存在": "是" if cur else "否",
                "旧商品名称": old.get("商品名称", ""),
                "新商品名称": cur.get("商品名称", ""),
                "旧出库数量": old.get("出库数量", ""),
                "新出库数量": cur.get("出库数量", ""),
                "新订单编号": cur.get("订单编号", ""),
                "新客户名称": cur.get("客户名称", ""),
                "新订单状态": cur.get("订单状态", ""),
                "新库存处理状态": cur.get("库存处理状态", ""),
                "新锁定数量": cur.get("锁定数量", ""),
                "新有效扣减数量": cur.get("有效扣减数量", ""),
                "新占用数量": cur.get("占用数量", ""),
                "新出库批次": cur.get("出库批次", ""),
                "新排查备注": cur.get("排查备注", ""),
            }
        )

    summary = {
        "query": query,
        "old_sku_rows": old_sku_rows,
        "current_sku_rows": current_sku_rows,
        "counts": {
            "old_outbound_rows": len(old_out_rows),
            "current_outbound_rows": len(current_out_rows),
            "current_inbound_rows": len(current_in_rows),
            "old_out_qty": sum(row["出库数量"] for row in old_out_rows),
            "current_out_qty": sum(row["出库数量"] for row in current_out_rows),
            "current_locked_qty": sum(row["锁定数量"] for row in current_out_rows),
            "current_deducted_qty": sum(row["有效扣减数量"] for row in current_out_rows),
            "current_occupied_qty": sum(row["占用数量"] for row in current_out_rows),
            "current_inbound_qty": sum(row["入库数量"] for row in current_in_rows),
            "current_batch_available": sum(row["可售剩余数量"] for row in current_in_rows),
        },
        "new_only_lines": [row for row in compare_rows if row["旧表存在"] == "否"],
        "old_only_lines": [row for row in compare_rows if row["新表存在"] == "否"],
    }

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    paths = {
        "summary": OUT_DIR / f"{slug}_summary.json",
        "compare": OUT_DIR / f"{slug}_line_compare.csv",
        "current_out": OUT_DIR / f"{slug}_current_outbound.csv",
        "old_out": OUT_DIR / f"{slug}_old_outbound.csv",
        "current_in": OUT_DIR / f"{slug}_current_inbound.csv",
    }
    paths["summary"].write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    write_csv(paths["compare"], compare_rows)
    write_csv(paths["current_out"], current_out_rows)
    write_csv(paths["old_out"], old_out_rows)
    write_csv(paths["current_in"], current_in_rows)
    summary["files"] = {key: str(value) for key, value in paths.items()}
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
