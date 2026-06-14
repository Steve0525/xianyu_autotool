import csv
import json
from collections import defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
SKU_TABLE_ID = "tblEuHjWUyEMAlmP"
INBOUND_TABLE_ID = "tblVxO6jdNT9Q25Z"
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
    sku_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE_ID}/records?page_size=500")
    inbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND_TABLE_ID}/records?page_size=500")

    sku_rows = {}
    for record in sku_records:
        fields = record.get("fields") or {}
        sku_rows[record["record_id"]] = {
            "SKU_record_id": record["record_id"],
            "货品名称": text_value(first_existing(fields, ("货品名称", "商品名称", "标准商品名称"))),
            "SKU状态": text_value(fields.get("SKU状态")),
            "台账_累积入库数量": number_value(fields.get("累积入库数量")),
            "台账_需求占用数量": number_value(fields.get("需求占用数量")),
            "台账_剩余库存": number_value(fields.get("剩余库存")),
            "官方售价": number_value(first_existing(fields, ("官方售价（元）", "官方售价（元)"))),
            "台账_库存总价值": number_value(fields.get("库存总价值")),
        }

    inbound_qty_by_sku = defaultdict(float)
    inbound_cost_by_sku = defaultdict(float)
    inbound_count_by_sku = defaultdict(int)
    for record in inbound_records:
        fields = record.get("fields") or {}
        qty = number_value(first_existing(fields, ("入库数量", "【填】入库数量")))
        cost = number_value(first_existing(fields, ("实际单件成本", "【填】实际单件成本", "进货价格")))
        sku_ids = link_ids(first_existing(fields, ("标准SKU（数据清洗用）", "标准SKU", "【填】标准SKU")))
        for sku_id in sku_ids:
            inbound_qty_by_sku[sku_id] += qty
            inbound_cost_by_sku[sku_id] += qty * cost
            inbound_count_by_sku[sku_id] += 1

    rows = []
    for sku_id, row in sku_rows.items():
        linked_qty = inbound_qty_by_sku.get(sku_id, 0.0)
        delta_qty = linked_qty - row["台账_累积入库数量"]
        if abs(delta_qty) < 0.000001:
            continue
        demand = row["台账_需求占用数量"]
        official_price = row["官方售价"]
        linked_remaining = linked_qty - demand
        rows.append(
            {
                **row,
                "按标准SKU关联汇总_入库数量": linked_qty,
                "入库数量差异_关联减台账": delta_qty,
                "关联入库批次数": inbound_count_by_sku.get(sku_id, 0),
                "按标准SKU关联汇总_入库实际成本": inbound_cost_by_sku.get(sku_id, 0.0),
                "若改用标准SKU关联_剩余库存": linked_remaining,
                "若改用标准SKU关联_库存总价值": linked_remaining * official_price,
                "当前台账与关联口径_库存价值差异": linked_remaining * official_price - row["台账_库存总价值"],
            }
        )

    rows.sort(key=lambda r: abs(r["当前台账与关联口径_库存价值差异"]), reverse=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    write_csv(OUT_DIR / "sku_inbound_rollup_mismatch.csv", rows)
    summary = {
        "mismatch_sku_count": len(rows),
        "total_qty_delta_linked_minus_ledger": sum(r["入库数量差异_关联减台账"] for r in rows),
        "total_inventory_value_delta_if_use_standard_sku_link": sum(r["当前台账与关联口径_库存价值差异"] for r in rows),
        "top": rows[:30],
        "csv": str(OUT_DIR / "sku_inbound_rollup_mismatch.csv"),
    }
    (OUT_DIR / "sku_inbound_rollup_mismatch_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
