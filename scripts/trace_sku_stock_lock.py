import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND = "tblVxO6jdNT9Q25Z"
OUTBOUND = "tblYdrsbDiXLrkhy"
ORDERS = "tblLu9VwlHhUGuMq"
SKU = "tblEuHjWUyEMAlmP"
QUERY = "Nina - 2026 东映GBC新品 - T恤（L）"
OUT_DIR = Path("data/feishu_backups/stock_lock_trace")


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


def field_text_contains(fields, needle):
    return needle in " ".join(text_value(v) for v in fields.values())


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row.keys()}) or ["empty"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main():
    sku_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU}/records?page_size=500")
    inbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500")
    outbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    order_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDERS}/records?page_size=500")

    matching_skus = []
    for record in sku_records:
        fields = record.get("fields") or {}
        if field_text_contains(fields, QUERY):
            matching_skus.append(record)

    sku_ids = {record["record_id"] for record in matching_skus}

    orders_by_id = {record["record_id"]: record for record in order_records}
    order_no_to_fields = {}
    for record in order_records:
        fields = record.get("fields") or {}
        no = text_value(first_existing(fields, ["订单编号", "订单ID", "订单号"]))
        if no:
            order_no_to_fields[no] = fields

    batches = []
    inbound_by_id = {}
    for record in inbound_records:
        fields = record.get("fields") or {}
        batch_sku_ids = []
        for name in ["标准SKU", "【填】标准SKU", "标准SKU（数据清洗用）"]:
            batch_sku_ids.extend(link_ids(fields.get(name)))
        is_match = bool(sku_ids.intersection(batch_sku_ids)) or QUERY in text_value(first_existing(fields, ["标准商品名称", "【填】标准商品名称", "商品名称"]))
        row = {
            "入库record_id": record["record_id"],
            "入库ID": text_value(first_existing(fields, ["入库ID", "编号"])),
            "标准商品名称": text_value(first_existing(fields, ["标准商品名称", "【填】标准商品名称", "商品名称"])),
            "标准SKU_record_id": " / ".join(batch_sku_ids),
            "入库数量": number_value(first_existing(fields, ["入库数量", "【填】入库数量"])),
            "已出库数量": number_value(first_existing(fields, ["【算】已出库数量", "已出库数量"])),
            "已锁定数量": number_value(first_existing(fields, ["【算】已锁定数量", "已锁定数量"])),
            "可售剩余数量": number_value(first_existing(fields, ["【算】可售剩余数量", "可售剩余数量"])),
            "剩余数量": number_value(first_existing(fields, ["【算】剩余数量", "剩余数量"])),
            "实际单件成本": number_value(first_existing(fields, ["【填】实际单件成本", "实际单件成本"])),
            "批次备注": text_value(first_existing(fields, ["【填】批次备注", "批次备注", "备注"])),
        }
        inbound_by_id[record["record_id"]] = row
        if is_match:
            batches.append(row)

    batch_ids = {row["入库record_id"] for row in batches}
    usage_rows = []
    usage_by_batch = defaultdict(lambda: {"locked": 0.0, "deducted": 0.0})
    target_outbound_rows = []

    for record in outbound_records:
        fields = record.get("fields") or {}
        linked_batches = []
        for name in ["出库批次", "【填】出库批次"]:
            linked_batches.extend(link_ids(fields.get(name)))
        linked_target_batches = [batch_id for batch_id in linked_batches if batch_id in batch_ids]

        outbound_sku_ids = []
        for name in ["标准SKU", "【填】标准SKU"]:
            outbound_sku_ids.extend(link_ids(fields.get(name)))
        outbound_sku_id_text = text_value(first_existing(fields, ["出库标准SKU_ID", "标准SKU_ID", "SKU_id"]))
        outbound_text_match = field_text_contains(fields, QUERY)
        is_target_sku = bool(sku_ids.intersection(outbound_sku_ids)) or any(sku_id in outbound_sku_id_text for sku_id in sku_ids) or outbound_text_match

        order_refs = []
        for name in ["订单", "订单表", "订单关联"]:
            order_refs.extend(link_ids(fields.get(name)))
        order_no = text_value(first_existing(fields, ["订单编号", "订单", "订单表"]))
        order_fields = {}
        if order_refs:
            order_fields = (orders_by_id.get(order_refs[0]) or {}).get("fields") or {}
        elif order_no in order_no_to_fields:
            order_fields = order_no_to_fields[order_no]

        line_no = text_value(first_existing(fields, ["订单明细编号", "出库明细编号", "编号"]))
        customer = text_value(first_existing(fields, ["客户名称", "客户", "买家昵称"]))
        if not customer:
            customer = text_value(first_existing(order_fields, ["客户名称", "客户", "买家昵称"]))
        order_status = text_value(first_existing(fields, ["订单状态", "状态"]))
        if not order_status:
            order_status = text_value(first_existing(order_fields, ["订单状态", "状态"]))

        locked = number_value(first_existing(fields, ["【算】锁定数量", "锁定数量"]))
        deducted = number_value(first_existing(fields, ["【算】有效扣减数量", "有效扣减数量"]))
        qty = number_value(first_existing(fields, ["出库数量", "【填】出库数量", "数量"]))
        stock_status = text_value(first_existing(fields, ["【填】库存处理状态", "库存处理状态"]))
        if locked == 0 and stock_status in {"预占库存", "已分拣"}:
            locked = qty
        if deducted == 0 and stock_status in {"已发货扣库", "已完成"}:
            deducted = qty

        base_row = {
            "出库record_id": record["record_id"],
            "订单明细编号": line_no,
            "订单编号": order_no,
            "客户名称": customer,
            "订单状态": order_status,
            "商品名称": text_value(first_existing(fields, ["商品名称", "商品名称（手动）", "标准商品名称"])),
            "出库数量": qty,
            "库存处理状态": stock_status,
            "锁定数量": locked,
            "有效扣减数量": deducted,
            "关联批次": " / ".join(linked_batches),
            "批次异常提示": text_value(first_existing(fields, ["【查】批次异常提示", "批次异常提示"])),
            "排查备注": text_value(first_existing(fields, ["【查】出库批次排查备注", "出库批次排查备注"])),
        }

        if is_target_sku:
            target_outbound_rows.append(base_row)

        for batch_id in linked_target_batches:
            row = dict(base_row)
            row["占用入库record_id"] = batch_id
            row["占用入库ID"] = inbound_by_id.get(batch_id, {}).get("入库ID", "")
            row["计入占用数量"] = locked + deducted
            usage_by_batch[batch_id]["locked"] += locked
            usage_by_batch[batch_id]["deducted"] += deducted
            usage_rows.append(row)

    for row in batches:
        usage = usage_by_batch[row["入库record_id"]]
        row["脚本统计锁定"] = usage["locked"]
        row["脚本统计已扣减"] = usage["deducted"]
        row["脚本统计总占用"] = usage["locked"] + usage["deducted"]
        row["脚本统计可售"] = row["入库数量"] - row["脚本统计总占用"]

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    write_csv(OUT_DIR / "nina_tshirt_l_batches.csv", batches)
    write_csv(OUT_DIR / "nina_tshirt_l_usage_rows.csv", usage_rows)
    write_csv(OUT_DIR / "nina_tshirt_l_all_outbound_rows.csv", target_outbound_rows)

    result = {
        "query": QUERY,
        "matching_skus": [
            {
                "record_id": record["record_id"],
                "fields": {key: text_value(value) for key, value in (record.get("fields") or {}).items()},
            }
            for record in matching_skus
        ],
        "batch_count": len(batches),
        "usage_count": len(usage_rows),
        "batches": batches,
        "usage_rows": usage_rows,
        "possible_magic_cat_rows": [
            row for row in target_outbound_rows if "魔法猫咪" in row.get("客户名称", "") or "魔法猫咪" in row.get("订单编号", "")
        ],
        "files": {
            "batches": str(OUT_DIR / "nina_tshirt_l_batches.csv"),
            "usage": str(OUT_DIR / "nina_tshirt_l_usage_rows.csv"),
            "all_outbound": str(OUT_DIR / "nina_tshirt_l_all_outbound_rows.csv"),
        },
    }
    (OUT_DIR / "nina_tshirt_l_trace.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
