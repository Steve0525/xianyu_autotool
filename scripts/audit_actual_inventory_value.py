import csv
import json
from collections import defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND_TABLE_ID = "tblVxO6jdNT9Q25Z"
SKU_TABLE_ID = "tblEuHjWUyEMAlmP"
OUT_DIR = Path("data/feishu_backups/dashboard_inventory_diff")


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
    if isinstance(value, dict):
        return value.get("record_ids") or []
    if isinstance(value, list):
        ids = []
        for item in value:
            ids.extend(link_ids(item))
        return ids
    return []


def first_existing(fields, names):
    for name in names:
        if name in fields:
            return fields.get(name)
    return None


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row.keys()}) or ["empty"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main():
    inbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND_TABLE_ID}/records?page_size=500")
    sku_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE_ID}/records?page_size=500")
    sku_names = {
        record["record_id"]: text_value((record.get("fields") or {}).get("货品名称"))
        for record in sku_records
    }

    rows = []
    totals = defaultdict(float)
    by_sku = defaultdict(lambda: defaultdict(float))

    for record in inbound_records:
        fields = record.get("fields") or {}
        qty = number_value(first_existing(fields, ("入库数量", "【填】入库数量")))
        deducted = number_value(first_existing(fields, ("【算】已出库数量", "已出库数量")))
        locked = number_value(first_existing(fields, ("【算】已锁定数量", "已锁定数量")))
        sellable = number_value(first_existing(fields, ("【算】可售剩余数量", "可售剩余数量")))
        cost = number_value(first_existing(fields, ("实际单件成本", "【填】实际单件成本", "进货价格")))
        sku_ids = link_ids(first_existing(fields, ("标准SKU（数据清洗用）", "标准SKU", "【填】标准SKU")))
        row = {
            "入库record_id": record["record_id"],
            "入库ID": text_value(first_existing(fields, ("入库ID", "编号"))),
            "标准商品名称": text_value(first_existing(fields, ("标准商品名称", "商品名称"))),
            "标准SKU": " ".join(sku_ids),
            "入库数量": qty,
            "已出库数量": deducted,
            "已锁定数量": locked,
            "可售剩余数量": sellable,
            "实际单件成本": cost,
            "可售库存成本": sellable * cost,
            "锁定库存成本": locked * cost,
            "未出库库存成本_含锁定": (sellable + locked) * cost,
        }
        rows.append(row)
        for key in ("入库数量", "已出库数量", "已锁定数量", "可售剩余数量", "可售库存成本", "锁定库存成本", "未出库库存成本_含锁定"):
            totals[key] += row[key]
        for sku_id in sku_ids:
            sku_bucket = by_sku[sku_id]
            sku_bucket["入库数量"] += qty
            sku_bucket["已出库数量"] += deducted
            sku_bucket["已锁定数量"] += locked
            sku_bucket["可售剩余数量"] += sellable
            sku_bucket["可售库存成本"] += sellable * cost
            sku_bucket["锁定库存成本"] += locked * cost
            sku_bucket["未出库库存成本_含锁定"] += (sellable + locked) * cost

    sku_rows = []
    for sku_id, values in by_sku.items():
        sku_rows.append({"SKU_record_id": sku_id, "货品名称": sku_names.get(sku_id, ""), **values})
    sku_rows.sort(key=lambda r: abs(r["可售库存成本"]), reverse=True)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    write_csv(OUT_DIR / "actual_inventory_value_by_batch.csv", rows)
    write_csv(OUT_DIR / "actual_inventory_value_by_sku.csv", sku_rows)
    summary = {
        "totals": dict(totals),
        "top_sku_by_sellable_cost": sku_rows[:30],
        "files": {
            "batch": str(OUT_DIR / "actual_inventory_value_by_batch.csv"),
            "sku": str(OUT_DIR / "actual_inventory_value_by_sku.csv"),
        },
    }
    (OUT_DIR / "actual_inventory_value_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
