import csv
import datetime as dt
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND = "tblVxO6jdNT9Q25Z"
OUTBOUND = "tblYdrsbDiXLrkhy"
ORDER = "tblLu9VwlHhUGuMq"
SKU = "tblEuHjWUyEMAlmP"
OUT_DIR = Path("data/feishu_backups/flow_health_simulation")

DEDUCT_STATUSES = {"已发货扣库", "已完成"}
LOCK_STATUSES = {"预占库存", "已分拣"}
NO_DEDUCT_STATUSES = {"已取消不扣库", "已退款取消", "已退回入库", "无需扣库"}
ORDER_SHIPPED_STATUSES = {"已发货", "确认签收", "部分发货"}
ORDER_WORKING_STATUSES = {"已分拣", "已打包", "已发视频"}
ORDER_NOT_READY_STATUSES = {"收到订单", "预售", "缺货等待", "暂时不发"}
ORDER_CANCEL_STATUSES = {"订单取消"}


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


def date_value(value):
    if value in (None, ""):
        return ""
    if isinstance(value, list) and value:
        return date_value(value[0])
    raw = text_value(value)
    if raw.isdigit() and len(raw) == 13:
        return dt.datetime.fromtimestamp(int(raw) / 1000).strftime("%Y-%m-%d")
    if raw.isdigit() and len(raw) == 10:
        return dt.datetime.fromtimestamp(int(raw)).strftime("%Y-%m-%d")
    if re.match(r"^\d+(\.\d+)?E\+\d+$", raw, re.I):
        return dt.datetime.fromtimestamp(float(raw) / 1000).strftime("%Y-%m-%d")
    return raw[:10]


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


def add_lookup_option_maps(maps, fields):
    for field in fields:
        name = field.get("field_name")
        prop = field.get("property") or {}
        target_table = prop.get("target_table") or (prop.get("filter_info") or {}).get("target_table")
        target_field = prop.get("target_field")
        if not name or not target_table or not target_field:
            continue
        try:
            target_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{target_table}/fields?page_size=100")
        except Exception:
            continue
        source = next((item for item in target_fields if item.get("field_id") == target_field), None)
        if not source:
            continue
        source_maps = option_maps([source])
        if source_maps:
            maps[name] = next(iter(source_maps.values()))


def field_text(record, field_name, maps):
    raw = (record.get("fields") or {}).get(field_name)
    fmap = maps.get(field_name) or {}
    if isinstance(raw, list):
        return " ".join(field_text({"fields": {field_name: item}}, field_name, maps) for item in raw).strip()
    text = text_value(raw)
    return fmap.get(text, fmap.get(text.lower(), text)).strip()


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row.keys()}) or ["empty"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def formula_text(field):
    prop = field.get("property") or {}
    return prop.get("formula_expression") or prop.get("formula") or ""


def row_base_outbound(record, maps):
    fields = record.get("fields") or {}
    return {
        "record_id": record["record_id"],
        "订单明细编号": text_value(fields.get("订单明细编号")),
        "订单编号": text_value(fields.get("订单表")),
        "商品名称": text_value(fields.get("商品名称")) or text_value(fields.get("商品名称（手动）")),
        "出库数量": number_value(fields.get("出库数量")),
        "出库日期": date_value(fields.get("出库日期")),
        "订单状态": field_text(record, "订单状态", maps),
        "库存处理状态": field_text(record, "【填】库存处理状态", maps),
        "出库批次": " / ".join(link_ids(fields.get("出库批次"))),
        "出库标准SKU_ID": text_value(fields.get("出库标准SKU_ID")),
        "批次标准SKU": text_value(fields.get("批次标准SKU")),
        "批次实际单件成本": number_value(fields.get("批次实际单件成本")),
        "出库成本": number_value(fields.get("出库成本")),
        "实际出库成本": number_value(fields.get("【算】实际出库成本")),
        "预估出库成本": number_value(fields.get("【算】预估出库成本")),
        "有效扣减数量": number_value(fields.get("【算】有效扣减数量")),
        "锁定数量": number_value(fields.get("【算】锁定数量")),
        "批次异常提示": text_value(fields.get("批次异常提示")),
        "成本核算口径": field_text(record, "成本核算口径", maps),
    }


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    fields = {
        "inbound": all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/fields?page_size=100"),
        "outbound": all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100"),
        "order": all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/fields?page_size=100"),
        "sku": all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU}/fields?page_size=100"),
    }
    maps = {key: option_maps(value) for key, value in fields.items()}
    add_lookup_option_maps(maps["outbound"], fields["outbound"])
    add_lookup_option_maps(maps["order"], fields["order"])
    if "订单状态" in maps["order"]:
        maps["outbound"]["订单状态"] = maps["order"]["订单状态"]

    records = {
        "inbound": all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500"),
        "outbound": all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500"),
        "order": all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/records?page_size=500"),
        "sku": all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU}/records?page_size=500"),
    }

    outbound_rows = [row_base_outbound(record, maps["outbound"]) for record in records["outbound"]]

    normal_ok = []
    shipped_missing_batch = []
    pending_missing_batch_cost_gap = []
    status_mismatch = []
    cancel_still_deducts = []
    batch_sku_mismatch = []
    zero_or_blank_cost_on_active = []
    zero_cost_likely_free = []
    zero_cost_not_obviously_free = []
    received_order_locked_or_deducted = []
    split_records = []

    for row in outbound_rows:
        has_batch = bool(row["出库批次"])
        inv_status = row["库存处理状态"]
        order_status = row["订单状态"]
        qty = row["出库数量"]
        active_for_profit = order_status in ORDER_SHIPPED_STATUSES or inv_status in DEDUCT_STATUSES

        if has_batch and inv_status in DEDUCT_STATUSES and row["有效扣减数量"] == qty and row["实际出库成本"] > 0:
            normal_ok.append(row)

        if order_status in ORDER_SHIPPED_STATUSES and inv_status not in DEDUCT_STATUSES and inv_status not in NO_DEDUCT_STATUSES:
            status_mismatch.append({**row, "问题": "订单已发货/签收，但库存处理状态未进入扣库态"})
        if order_status in ORDER_WORKING_STATUSES and inv_status not in LOCK_STATUSES and inv_status not in DEDUCT_STATUSES:
            status_mismatch.append({**row, "问题": "订单已分拣/打包/发视频，但库存处理状态没有锁定或扣库"})
        if order_status in ORDER_NOT_READY_STATUSES and inv_status in DEDUCT_STATUSES:
            status_mismatch.append({**row, "问题": "订单未进入发货链路，但库存处理状态已扣库"})
        if order_status in ORDER_CANCEL_STATUSES and inv_status not in NO_DEDUCT_STATUSES:
            status_mismatch.append({**row, "问题": "订单取消，但库存处理状态仍可能锁定/扣库"})

        if not has_batch and (order_status in ORDER_SHIPPED_STATUSES or inv_status in DEDUCT_STATUSES):
            shipped_missing_batch.append({**row, "问题": "已发货/已完成但没有出库批次，当前批次成本会缺失"})
        if not has_batch and order_status in ORDER_NOT_READY_STATUSES:
            pending_missing_batch_cost_gap.append({**row, "问题": "未采购/预售/缺货无批次，当前缺少SKU基准成本兜底会影响预估利润"})
        if order_status in ORDER_CANCEL_STATUSES or inv_status in NO_DEDUCT_STATUSES:
            if row["有效扣减数量"] > 0 or row["实际出库成本"] > 0 or row["锁定数量"] > 0:
                cancel_still_deducts.append({**row, "问题": "取消/无需扣库记录仍在扣减、锁定或计成本"})
        if has_batch and row["批次标准SKU"] and row["出库标准SKU_ID"] and row["出库标准SKU_ID"] not in row["批次标准SKU"]:
            batch_sku_mismatch.append({**row, "问题": "出库标准SKU与批次标准SKU不一致"})
        if active_for_profit and row["实际出库成本"] <= 0 and row["成本核算口径"] not in {"无需追溯", "旧成本"}:
            zero_or_blank_cost_on_active.append({**row, "问题": "活跃/已扣库记录实际成本为空或为0"})
            if any(marker in row["商品名称"] for marker in ("满赠", "免费", "白嫖", "特典")):
                zero_cost_likely_free.append(row)
            else:
                zero_cost_not_obviously_free.append(row)
        if order_status == "收到订单" and (row["锁定数量"] > 0 or row["有效扣减数量"] > 0):
            received_order_locked_or_deducted.append({**row, "问题": "收到订单状态下已锁定或扣库"})
        if "拆分生成" in row.get("成本核算口径", "") or "拆分生成" in row.get("批次异常提示", "") or "拆" in row["订单明细编号"]:
            split_records.append(row)

    inbound_negative = []
    for record in records["inbound"]:
        field = record.get("fields") or {}
        available = number_value(field.get("【算】可售剩余数量"))
        remaining = number_value(field.get("剩余数量"))
        if available < 0 or remaining < 0:
            inbound_negative.append(
                {
                    "record_id": record["record_id"],
                    "入库ID": text_value(field.get("入库ID")),
                    "标准商品名称": text_value(field.get("标准商品名称")),
                    "入库数量": number_value(field.get("入库数量")),
                    "已出库数量": number_value(field.get("【算】已出库数量")),
                    "已锁定数量": number_value(field.get("【算】已锁定数量")),
                    "可售剩余数量": available,
                    "剩余数量": remaining,
                }
            )

    field_dependency_risks = []
    keywords = ("成本", "利润", "毛利", "剩余", "库存", "出库")
    for table_key, table_fields in fields.items():
        for field in table_fields:
            name = field.get("field_name", "")
            formula = formula_text(field)
            prop = field.get("property") or {}
            target_table = prop.get("target_table") or (prop.get("filter_info") or {}).get("target_table") or ""
            target_field = prop.get("target_field") or ""
            if any(word in name for word in keywords):
                field_dependency_risks.append(
                    {
                        "表": table_key,
                        "字段": name,
                        "类型": field.get("type"),
                        "查找目标表": target_table,
                        "查找目标字段": target_field,
                        "公式": formula,
                    }
                )

    files = {
        "normal_batch_flow_ok.csv": normal_ok[:500],
        "shipped_missing_batch_cost_gap.csv": shipped_missing_batch,
        "pending_missing_batch_cost_gap.csv": pending_missing_batch_cost_gap,
        "status_mismatch.csv": status_mismatch,
        "cancel_still_deducts.csv": cancel_still_deducts,
        "batch_sku_mismatch.csv": batch_sku_mismatch,
        "zero_or_blank_cost_on_active.csv": zero_or_blank_cost_on_active,
        "zero_cost_likely_free.csv": zero_cost_likely_free,
        "zero_cost_not_obviously_free.csv": zero_cost_not_obviously_free,
        "received_order_locked_or_deducted.csv": received_order_locked_or_deducted,
        "inbound_negative_stock.csv": inbound_negative,
        "split_records_sample.csv": split_records[:500],
        "field_dependency_risks.csv": field_dependency_risks,
    }
    for filename, rows in files.items():
        write_csv(OUT_DIR / filename, rows)

    summary = {
        "records": {key: len(value) for key, value in records.items()},
        "outbound_status_counts": dict(Counter(row["库存处理状态"] or "(空)" for row in outbound_rows)),
        "order_status_counts_on_outbound": dict(Counter(row["订单状态"] or "(空)" for row in outbound_rows)),
        "normal_batch_flow_ok_sample_count": len(normal_ok),
        "shipped_missing_batch_cost_gap": len(shipped_missing_batch),
        "pending_missing_batch_cost_gap": len(pending_missing_batch_cost_gap),
        "status_mismatch": len(status_mismatch),
        "cancel_still_deducts": len(cancel_still_deducts),
        "batch_sku_mismatch": len(batch_sku_mismatch),
        "zero_or_blank_cost_on_active": len(zero_or_blank_cost_on_active),
        "zero_cost_likely_free": len(zero_cost_likely_free),
        "zero_cost_not_obviously_free": len(zero_cost_not_obviously_free),
        "received_order_locked_or_deducted": len(received_order_locked_or_deducted),
        "inbound_negative_stock": len(inbound_negative),
        "split_record_sample_count": len(split_records),
        "out_dir": str(OUT_DIR),
        "files": {key: str(OUT_DIR / key) for key in files},
    }
    (OUT_DIR / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
