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
OUTBOUND_TABLE_ID = "tblYdrsbDiXLrkhy"
ORDER_TABLE_ID = "tblLu9VwlHhUGuMq"
OUT_DIR = Path("data/feishu_backups/shiguang_stand_audit")

TARGET_KEYWORDS = ("2026四谎上海快闪",)
TARGET_TYPES = ("场景立牌", "亚克力摆件")
EXCLUDED_STATUSES = {"已取消不扣库", "已退款取消", "已退回入库", "无需扣库"}
LOCKED_STATUSES = {"预占库存", "已分拣"}
DEDUCTED_STATUSES = {"已发货扣库", "已完成"}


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


def record_text(fields):
    return " ".join(text_value(value) for value in fields.values())


def is_target_name(name):
    return all(keyword in name for keyword in TARGET_KEYWORDS) and any(kind in name for kind in TARGET_TYPES)


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row.keys()}) or ["empty"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def normalize_variant(name):
    normalized = name
    for token in ("（免费）", "(免费)", "免费", "（白嫖）", "(白嫖)", "白嫖", "（摩多摩多）", "(摩多摩多)"):
        normalized = normalized.replace(token, "")
    return normalized.strip()


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    sku_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE_ID}/records?page_size=500")
    inbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND_TABLE_ID}/records?page_size=500")
    outbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND_TABLE_ID}/records?page_size=500")
    order_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER_TABLE_ID}/records?page_size=500")

    orders_by_id = {record["record_id"]: record for record in order_records}

    sku_rows = []
    sku_names = set()
    for record in sku_records:
        fields = record.get("fields") or {}
        name = text_value(fields.get("货品名称"))
        if is_target_name(name):
            sku_names.add(name)
            sku_rows.append(
                {
                    "record_id": record["record_id"],
                    "货品名称": name,
                    "累积入库数量_标准商品名称": number_value(fields.get("【算】累积入库数量（标准商品名称）")),
                    "需求占用数量": number_value(fields.get("需求占用数量")),
                    "剩余库存": number_value(fields.get("剩余库存")),
                    "库存总价值": number_value(fields.get("库存总价值")),
                    "官方售价": number_value(fields.get("官方售价（元）")),
                }
            )

    inbound_rows = []
    inbound_by_name = defaultdict(lambda: defaultdict(float))
    batch_name_by_id = {}
    for record in inbound_records:
        fields = record.get("fields") or {}
        standard_name = text_value(fields.get("标准商品名称"))
        original_name = text_value(fields.get("商品名称"))
        text = record_text(fields)
        if is_target_name(standard_name) or is_target_name(original_name) or (
            "2026四谎上海快闪" in text and any(kind in text for kind in TARGET_TYPES)
        ):
            qty = number_value(fields.get("入库数量"))
            deducted = number_value(fields.get("【算】已出库数量"))
            locked = number_value(fields.get("【算】已锁定数量"))
            sellable = number_value(fields.get("【算】可售剩余数量"))
            batch_name_by_id[record["record_id"]] = standard_name
            inbound_by_name[standard_name]["入库数量"] += qty
            inbound_by_name[standard_name]["已出库数量"] += deducted
            inbound_by_name[standard_name]["已锁定数量"] += locked
            inbound_by_name[standard_name]["可售剩余数量"] += sellable
            inbound_rows.append(
                {
                    "record_id": record["record_id"],
                    "入库ID": text_value(fields.get("入库ID")),
                    "原始商品名称": original_name,
                    "标准商品名称": standard_name,
                    "入库数量": qty,
                    "已出库数量": deducted,
                    "已锁定数量": locked,
                    "可售剩余数量": sellable,
                    "实际单件成本": number_value(fields.get("实际单件成本")),
                    "批次备注": text_value(fields.get("批次备注")),
                }
            )

    # Include exact SKU names even if no inbound row was matched by target text.
    for name in sku_names:
        inbound_by_name[name]

    outbound_rows = []
    outbound_by_name = defaultdict(lambda: defaultdict(float))
    possible_old_name_rows = []
    batch_name_mismatch_rows = []
    active_unbatched_rows = []

    target_fragments = set(sku_names)
    target_fragments.update(row["标准商品名称"] for row in inbound_rows if row["标准商品名称"])
    target_fragments.update(row["原始商品名称"] for row in inbound_rows if row["原始商品名称"])
    normalized_target_fragments = {normalize_variant(name) for name in target_fragments if name}

    for record in outbound_records:
        fields = record.get("fields") or {}
        name = text_value(fields.get("商品名称"))
        manual_name = text_value(fields.get("商品名称（手动）"))
        scan_name = text_value(fields.get("商品名称（扫码）"))
        text = record_text(fields)
        linked_batches = link_ids(fields.get("出库批次"))
        linked_batch_names = [batch_name_by_id.get(batch_id, "") for batch_id in linked_batches]
        batch_product_name = text_value(fields.get("批次商品名称")) or " / ".join(filter(None, linked_batch_names))
        is_target = (
            is_target_name(name)
            or is_target_name(manual_name)
            or is_target_name(scan_name)
            or any(batch_name_by_id.get(batch_id) for batch_id in linked_batches)
            or ("2026四谎上海快闪" in text and any(kind in text for kind in TARGET_TYPES))
        )
        if not is_target:
            continue

        status = text_value(fields.get("【填】库存处理状态")) or text_value(fields.get("库存处理状态"))
        qty = number_value(fields.get("出库数量"))
        locked = number_value(fields.get("【算】锁定数量"))
        deducted = number_value(fields.get("【算】有效扣减数量"))
        if locked == 0 and status in LOCKED_STATUSES:
            locked = qty
        if deducted == 0 and status in DEDUCTED_STATUSES:
            deducted = qty
        active_qty = 0.0 if status in EXCLUDED_STATUSES else qty
        used_name = name or manual_name or scan_name

        order_ids = link_ids(first_existing(fields, ("订单", "订单表", "关联订单")))
        order_fields = (orders_by_id.get(order_ids[0], {}).get("fields") or {}) if order_ids else {}
        order_no = text_value(first_existing(order_fields, ("订单编号", "订单ID", "订单号"))) or text_value(
            first_existing(fields, ("订单编号", "订单", "订单表"))
        )
        order_status = text_value(first_existing(order_fields, ("订单状态", "状态"))) or text_value(
            first_existing(fields, ("订单状态", "状态"))
        )

        row = {
            "record_id": record["record_id"],
            "订单编号": order_no,
            "客户名称": text_value(first_existing(order_fields, ("客户名称", "客户", "买家昵称")))
            or text_value(first_existing(fields, ("客户名称", "客户", "买家昵称"))),
            "订单状态": order_status,
            "商品名称": name,
            "商品名称（手动）": manual_name,
            "商品名称（扫码）": scan_name,
            "出库数量": qty,
            "库存处理状态": status,
            "锁定数量": locked,
            "有效扣减数量": deducted,
            "有效占用数量": locked + deducted,
            "活动占用数量_按需求公式口径": active_qty,
            "出库批次": " / ".join(linked_batches),
            "批次商品名称": batch_product_name,
            "批次异常提示": text_value(fields.get("批次异常提示")) or text_value(fields.get("【查】批次异常提示")),
        }
        outbound_rows.append(row)

        outbound_by_name[used_name]["出库数量"] += qty
        outbound_by_name[used_name]["锁定数量"] += locked
        outbound_by_name[used_name]["有效扣减数量"] += deducted
        outbound_by_name[used_name]["有效占用数量"] += locked + deducted
        outbound_by_name[used_name]["活动占用数量_按需求公式口径"] += active_qty

        if not linked_batches and status not in EXCLUDED_STATUSES:
            active_unbatched_rows.append(row)
        if linked_batches and batch_product_name and used_name and used_name != batch_product_name:
            batch_name_mismatch_rows.append(row)

        normalized_used = normalize_variant(used_name)
        if used_name not in sku_names and normalized_used in normalized_target_fragments:
            possible_old_name_rows.append(row)
        elif "2026四谎上海快闪" in used_name and any(kind in used_name for kind in TARGET_TYPES) and used_name not in sku_names:
            possible_old_name_rows.append(row)

    reconciliation_rows = []
    all_names = sorted(set(sku_names) | set(inbound_by_name) | set(outbound_by_name))
    for name in all_names:
        sku = next((row for row in sku_rows if row["货品名称"] == name), {})
        inbound = inbound_by_name.get(name, {})
        outbound = outbound_by_name.get(name, {})
        formula_remaining = sku.get("剩余库存", 0.0)
        batch_remaining = inbound.get("可售剩余数量", 0.0)
        demand_formula_qty = sku.get("需求占用数量", 0.0)
        actual_demand_qty = outbound.get("活动占用数量_按需求公式口径", 0.0)
        reconciliation_rows.append(
            {
                "名称": name,
                "SKU剩余库存": formula_remaining,
                "批次可售剩余": batch_remaining,
                "SKU需求占用数量": demand_formula_qty,
                "出库按商品名称活动占用": actual_demand_qty,
                "入库数量": inbound.get("入库数量", 0.0),
                "批次已出库": inbound.get("已出库数量", 0.0),
                "批次已锁定": inbound.get("已锁定数量", 0.0),
                "出库有效扣减": outbound.get("有效扣减数量", 0.0),
                "出库锁定": outbound.get("锁定数量", 0.0),
                "差异_SKU剩余减批次可售": formula_remaining - batch_remaining,
                "差异_SKU需求减出库活动占用": demand_formula_qty - actual_demand_qty,
            }
        )

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    files = {
        "summary": OUT_DIR / f"summary_{stamp}.json",
        "reconciliation": OUT_DIR / f"reconciliation_{stamp}.csv",
        "sku": OUT_DIR / f"sku_rows_{stamp}.csv",
        "inbound": OUT_DIR / f"inbound_batches_{stamp}.csv",
        "outbound": OUT_DIR / f"outbound_rows_{stamp}.csv",
        "possible_old_names": OUT_DIR / f"possible_old_name_outbound_{stamp}.csv",
        "batch_name_mismatch": OUT_DIR / f"batch_name_mismatch_{stamp}.csv",
        "active_unbatched": OUT_DIR / f"active_unbatched_{stamp}.csv",
    }
    write_csv(files["reconciliation"], reconciliation_rows)
    write_csv(files["sku"], sku_rows)
    write_csv(files["inbound"], inbound_rows)
    write_csv(files["outbound"], outbound_rows)
    write_csv(files["possible_old_names"], possible_old_name_rows)
    write_csv(files["batch_name_mismatch"], batch_name_mismatch_rows)
    write_csv(files["active_unbatched"], active_unbatched_rows)

    summary = {
        "counts": {
            "sku_rows": len(sku_rows),
            "inbound_batches": len(inbound_rows),
            "outbound_rows": len(outbound_rows),
            "possible_old_name_outbound_rows": len(possible_old_name_rows),
            "batch_name_mismatch_rows": len(batch_name_mismatch_rows),
            "active_unbatched_rows": len(active_unbatched_rows),
        },
        "reconciliation": reconciliation_rows,
        "possible_old_name_samples": possible_old_name_rows[:30],
        "batch_name_mismatch_samples": batch_name_mismatch_rows[:30],
        "active_unbatched_samples": active_unbatched_rows[:30],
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
