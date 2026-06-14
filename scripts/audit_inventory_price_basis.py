import csv
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
SKU_TABLE_ID = "tblEuHjWUyEMAlmP"
INBOUND_TABLE_ID = "tblVxO6jdNT9Q25Z"
OUT_DIR = Path("data/feishu_backups/inventory_price_audit")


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


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row.keys()}) or ["empty"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    sku_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE_ID}/records?page_size=500")
    inbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND_TABLE_ID}/records?page_size=500")

    actual_by_name = defaultdict(lambda: defaultdict(float))
    abnormal_batches = []
    for record in inbound_records:
        fields = record.get("fields") or {}
        name = text_value(fields.get("标准商品名称"))
        qty = number_value(fields.get("入库数量"))
        shipped = number_value(fields.get("【算】已出库数量"))
        locked = number_value(fields.get("【算】已锁定数量"))
        sellable = number_value(fields.get("【算】可售剩余数量"))
        cost = number_value(fields.get("实际单件成本"))
        if not name:
            continue
        actual_by_name[name]["入库数量"] += qty
        actual_by_name[name]["已出库数量"] += shipped
        actual_by_name[name]["已锁定数量"] += locked
        actual_by_name[name]["可售剩余数量"] += sellable
        actual_by_name[name]["实际入库成本"] += qty * cost
        actual_by_name[name]["实际可售库存成本"] += sellable * cost
        actual_by_name[name]["实际可售加锁定库存成本"] += (sellable + locked) * cost
        actual_by_name[name]["已锁定库存成本"] += locked * cost
        if qty and cost <= 0 and "免费" not in text_value(fields.get("批次备注")):
            abnormal_batches.append(
                {
                    "record_id": record["record_id"],
                    "入库ID": text_value(fields.get("入库ID")),
                    "标准商品名称": name,
                    "入库数量": qty,
                    "实际单件成本": cost,
                    "批次备注": text_value(fields.get("批次备注")),
                    "成本处理方式": text_value(fields.get("成本处理方式")),
                }
            )

    rows = []
    totals = defaultdict(float)
    for record in sku_records:
        fields = record.get("fields") or {}
        name = text_value(fields.get("货品名称"))
        actual = actual_by_name.get(name, {})
        official_price = number_value(fields.get("官方售价（元）"))
        cumulative_inbound = number_value(fields.get("【算】累积入库数量（标准商品名称）"))
        demand = number_value(fields.get("需求占用数量"))
        remaining = number_value(fields.get("剩余库存"))
        sku_inventory_value = number_value(fields.get("库存总价值"))
        sku_inbound_value = number_value(fields.get("库存进货总价"))
        sku_outbound_value = number_value(fields.get("库存出库总价值"))
        expected_purchase_value = actual.get("实际入库成本", 0.0)
        expected_sellable_value = actual.get("实际可售库存成本", 0.0)
        expected_sellable_locked_value = actual.get("实际可售加锁定库存成本", 0.0)
        shortage_value = remaining * official_price if remaining < 0 else 0.0
        row = {
            "record_id": record["record_id"],
            "货品名称": name,
            "官方售价": official_price,
            "SKU_累积入库数量": cumulative_inbound,
            "SKU_需求占用数量": demand,
            "SKU_剩余库存": remaining,
            "SKU_库存总价值": sku_inventory_value,
            "SKU_库存进货总价": sku_inbound_value,
            "SKU_库存出库总价值": sku_outbound_value,
            "批次_入库数量": actual.get("入库数量", 0.0),
            "批次_已出库数量": actual.get("已出库数量", 0.0),
            "批次_已锁定数量": actual.get("已锁定数量", 0.0),
            "批次_可售剩余数量": actual.get("可售剩余数量", 0.0),
            "应有_实际入库总成本": expected_purchase_value,
            "应有_实际可售库存成本": expected_sellable_value,
            "应有_实际可售加锁定库存成本": expected_sellable_locked_value,
            "应有_缺货预估成本": shortage_value,
            "差异_库存进货总价减实际入库成本": sku_inbound_value - expected_purchase_value,
            "差异_库存总价值减实际可售成本": sku_inventory_value - expected_sellable_value,
            "差异_库存总价值减可售加锁定成本": sku_inventory_value - expected_sellable_locked_value,
        }
        rows.append(row)
        for key, value in row.items():
            if isinstance(value, (int, float)):
                totals[key] += value

    rows.sort(key=lambda row: abs(row["差异_库存进货总价减实际入库成本"]), reverse=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    files = {
        "sku_price_audit": OUT_DIR / f"sku_price_audit_{stamp}.csv",
        "abnormal_batches": OUT_DIR / f"abnormal_cost_batches_{stamp}.csv",
        "summary": OUT_DIR / f"summary_{stamp}.json",
    }
    write_csv(files["sku_price_audit"], rows)
    write_csv(files["abnormal_batches"], abnormal_batches)

    summary = {
        "totals": {key: round(value, 2) for key, value in totals.items()},
        "top_purchase_value_diff": rows[:30],
        "top_inventory_value_diff": sorted(rows, key=lambda row: abs(row["差异_库存总价值减实际可售成本"]), reverse=True)[:30],
        "abnormal_batches_count": len(abnormal_batches),
        "abnormal_batches_sample": abnormal_batches[:30],
        "files": {key: str(path) for key, path in files.items()},
    }
    files["summary"].write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
