import csv
import json
from collections import defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
BACKUP_PATHS = [
    Path("data/feishu_backups/feishu_backup_20260521_012220.json"),
    Path("data/feishu_backups/feishu_backup_20260521_153357.json"),
]
SKU_TABLE_ID = "tblEuHjWUyEMAlmP"
INBOUND_TABLE_ID = "tblVxO6jdNT9Q25Z"
OUTBOUND_TABLE_ID = "tblYdrsbDiXLrkhy"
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
    if isinstance(value, dict):
        return value.get("record_ids") or []
    if isinstance(value, list):
        ids = []
        for item in value:
            ids.extend(link_ids(item))
        return ids
    return []


def load_backup_table(path, table_id):
    data = json.loads(path.read_text(encoding="utf-8"))
    for item in data.get("tables") or []:
        if (item.get("table") or {}).get("table_id") == table_id:
            return item.get("records") or []
    raise RuntimeError(f"Backup table not found: {table_id} in {path}")


def first_existing(fields, names):
    for name in names:
        if name in fields:
            return fields.get(name)
    return None


def sku_name(fields):
    return text_value(first_existing(fields, ("货品名称", "商品名称", "标准商品名称", "名称")))


def sku_row(record, source):
    fields = record.get("fields") or {}
    inbound_qty = number_value(fields.get("累积入库数量"))
    demand_qty = number_value(fields.get("需求占用数量"))
    remaining_qty = number_value(fields.get("剩余库存"))
    official_price = number_value(first_existing(fields, ("官方售价（元）", "官方售价（元)")))
    inventory_value = number_value(fields.get("库存总价值"))
    inbound_value = number_value(fields.get("库存进货总价"))
    outbound_value = number_value(fields.get("库存出库总价值"))

    # Formula fields sometimes are unavailable in older backup snapshots. Rebuild
    # the same formula so old/current can be compared on the same basis.
    calc_inventory_value = remaining_qty * official_price
    calc_inbound_value = inbound_qty * official_price
    calc_outbound_value = demand_qty * official_price
    return {
        "source": source,
        "record_id": record.get("record_id") or record.get("id"),
        "货品名称": sku_name(fields),
        "SKU状态": text_value(fields.get("SKU状态")),
        "官方售价": official_price,
        "累积入库数量": inbound_qty,
        "需求占用数量": demand_qty,
        "剩余库存": remaining_qty,
        "库存总价值": inventory_value if inventory_value else calc_inventory_value,
        "库存进货总价": inbound_value if inbound_value else calc_inbound_value,
        "库存出库总价值": outbound_value if outbound_value else calc_outbound_value,
        "公式库存总价值": calc_inventory_value,
        "公式库存进货总价": calc_inbound_value,
        "公式库存出库总价值": calc_outbound_value,
        "正库存总价": max(inventory_value if inventory_value else calc_inventory_value, 0.0),
        "缺货/预售总价": min(inventory_value if inventory_value else calc_inventory_value, 0.0),
    }


def inbound_row(record, source):
    fields = record.get("fields") or {}
    qty = number_value(first_existing(fields, ("入库数量", "【填】入库数量")))
    cost = number_value(first_existing(fields, ("【填】实际单件成本", "实际单件成本", "进货价格", "货品单价")))
    total = number_value(first_existing(fields, ("进货总价", "【算】入库总成本", "入库总成本")))
    if not total and qty and cost:
        total = qty * cost
    return {
        "source": source,
        "record_id": record.get("record_id") or record.get("id"),
        "入库ID": text_value(first_existing(fields, ("入库ID", "编号"))),
        "商品名称": text_value(first_existing(fields, ("标准商品名称", "商品名称", "原始商品名称"))),
        "入库数量": qty,
        "实际单件成本": cost,
        "入库成本合计": total,
    }


def outbound_row(record, source):
    fields = record.get("fields") or {}
    qty = number_value(first_existing(fields, ("出库数量", "【填】出库数量", "数量")))
    status = text_value(first_existing(fields, ("【填】库存处理状态", "库存处理状态")))
    batch_ids = link_ids(first_existing(fields, ("出库批次", "【填】出库批次")))
    return {
        "source": source,
        "record_id": record.get("record_id") or record.get("id"),
        "订单明细编号": text_value(first_existing(fields, ("订单明细编号", "出库明细编号", "编号"))),
        "商品名称": text_value(first_existing(fields, ("标准商品名称", "商品名称", "商品名称（手动）"))),
        "出库数量": qty,
        "库存处理状态": status,
        "出库批次": " ".join(batch_ids),
        "锁定数量": number_value(first_existing(fields, ("【算】锁定数量", "锁定数量"))),
        "有效扣减数量": number_value(first_existing(fields, ("【算】有效扣减数量", "有效扣减数量"))),
        "最终出库成本": number_value(first_existing(fields, ("最终出库成本", "【算】实际出库成本", "出库成本", "出库总价"))),
    }


def aggregate_sku(rows):
    return {
        "SKU记录数": len(rows),
        "累积入库数量": sum(r["累积入库数量"] for r in rows),
        "需求占用数量": sum(r["需求占用数量"] for r in rows),
        "剩余库存": sum(r["剩余库存"] for r in rows),
        "库存总价值": sum(r["库存总价值"] for r in rows),
        "库存进货总价": sum(r["库存进货总价"] for r in rows),
        "库存出库总价值": sum(r["库存出库总价值"] for r in rows),
        "缺货/预售总价": sum(r["缺货/预售总价"] for r in rows),
        "正库存总价": sum(r["正库存总价"] for r in rows),
    }


def aggregate_simple(rows, value_key):
    return {
        "记录数": len(rows),
        value_key: sum(r[value_key] for r in rows),
    }


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = sorted({k for row in rows for k in row.keys()}) or ["empty"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def compare_rows(old_rows, current_rows, key="record_id"):
    old_by_key = {r[key]: r for r in old_rows if r.get(key)}
    cur_by_key = {r[key]: r for r in current_rows if r.get(key)}
    rows = []
    numeric_keys = [
        "官方售价",
        "累积入库数量",
        "需求占用数量",
        "剩余库存",
        "库存总价值",
        "库存进货总价",
        "库存出库总价值",
        "缺货/预售总价",
        "正库存总价",
    ]
    for item_key in sorted(set(old_by_key) | set(cur_by_key)):
        old = old_by_key.get(item_key, {})
        cur = cur_by_key.get(item_key, {})
        row = {
            "record_id": item_key,
            "旧表存在": "是" if old else "否",
            "当前存在": "是" if cur else "否",
            "旧货品名称": old.get("货品名称", ""),
            "当前货品名称": cur.get("货品名称", ""),
            "当前SKU状态": cur.get("SKU状态", ""),
        }
        for nk in numeric_keys:
            row[f"旧_{nk}"] = old.get(nk, 0.0)
            row[f"当前_{nk}"] = cur.get(nk, 0.0)
            row[f"差异_{nk}"] = cur.get(nk, 0.0) - old.get(nk, 0.0)
        rows.append(row)
    return rows


def top_by_abs(rows, field, limit=30):
    return sorted(rows, key=lambda r: abs(r.get(field, 0.0)), reverse=True)[:limit]


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    current_sku = [sku_row(r, "current") for r in all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE_ID}/records?page_size=500")]
    current_inbound = [inbound_row(r, "current") for r in all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND_TABLE_ID}/records?page_size=500")]
    current_outbound = [outbound_row(r, "current") for r in all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND_TABLE_ID}/records?page_size=500")]

    summary = {
        "current": {
            "sku": aggregate_sku(current_sku),
            "inbound": aggregate_simple(current_inbound, "入库成本合计"),
            "outbound": aggregate_simple(current_outbound, "最终出库成本"),
        },
        "backups": {},
        "notes": [
            "SKU dashboard formulas found in table use official price: stock value = remaining stock * official price; inbound value = cumulative inbound * official price; outbound value = demand occupied * official price.",
            "Negative shortage/pre-sale total here is calculated as sum of rows where remaining stock < 0: remaining stock * official price.",
        ],
    }

    write_csv(OUT_DIR / "current_sku_metrics.csv", current_sku)
    write_csv(OUT_DIR / "current_inbound_costs.csv", current_inbound)
    write_csv(OUT_DIR / "current_outbound_costs.csv", current_outbound)

    for backup_path in BACKUP_PATHS:
        label = backup_path.stem
        old_sku = [sku_row(r, label) for r in load_backup_table(backup_path, SKU_TABLE_ID)]
        old_inbound = [inbound_row(r, label) for r in load_backup_table(backup_path, INBOUND_TABLE_ID)]
        old_outbound = [outbound_row(r, label) for r in load_backup_table(backup_path, OUTBOUND_TABLE_ID)]
        sku_diff = compare_rows(old_sku, current_sku)
        write_csv(OUT_DIR / f"{label}_sku_diff.csv", sku_diff)
        write_csv(OUT_DIR / f"{label}_top_inventory_value_diff.csv", top_by_abs(sku_diff, "差异_库存总价值"))
        write_csv(OUT_DIR / f"{label}_top_shortage_value_diff.csv", top_by_abs(sku_diff, "差异_缺货/预售总价"))
        write_csv(OUT_DIR / f"{label}_top_inbound_value_diff.csv", top_by_abs(sku_diff, "差异_库存进货总价"))
        write_csv(OUT_DIR / f"{label}_top_demand_qty_diff.csv", top_by_abs(sku_diff, "差异_需求占用数量"))
        write_csv(OUT_DIR / f"{label}_top_inbound_qty_diff.csv", top_by_abs(sku_diff, "差异_累积入库数量"))

        old_summary = {
            "sku": aggregate_sku(old_sku),
            "inbound": aggregate_simple(old_inbound, "入库成本合计"),
            "outbound": aggregate_simple(old_outbound, "最终出库成本"),
        }
        deltas = defaultdict(dict)
        for section, values in old_summary.items():
            for k, v in values.items():
                deltas[section][k] = summary["current"][section].get(k, 0.0) - v
        summary["backups"][label] = {
            "path": str(backup_path),
            "old": old_summary,
            "delta_current_minus_old": deltas,
            "top_inventory_value_diff": top_by_abs(sku_diff, "差异_库存总价值", 10),
            "top_shortage_value_diff": top_by_abs(sku_diff, "差异_缺货/预售总价", 10),
            "top_inbound_value_diff": top_by_abs(sku_diff, "差异_库存进货总价", 10),
            "top_demand_qty_diff": top_by_abs(sku_diff, "差异_需求占用数量", 10),
        }

    (OUT_DIR / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
