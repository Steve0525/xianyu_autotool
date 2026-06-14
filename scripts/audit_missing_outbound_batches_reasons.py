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
SKU = "tblEuHjWUyEMAlmP"

CANCEL_OR_NO_DEDUCT = {"已取消不扣库", "已退款取消", "无需扣库"}
ACTIVE_DEDUCT_OR_LOCK = {"预占库存", "已分拣", "已发货扣库", "已完成"}


def link_ids(value):
    ids = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                ids.extend(item.get("record_ids") or [])
    elif isinstance(value, dict):
        ids.extend(value.get("record_ids") or [])
    return ids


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
        return sum(number_value(item) for item in value)
    if isinstance(value, dict):
        for key in ("value", "number", "text"):
            if key in value:
                return number_value(value[key])
    try:
        return float(str(value).replace(",", "").strip())
    except ValueError:
        return 0.0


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
        if not name or not options:
            continue
        maps[name] = {option["id"]: option["name"] for option in options if option.get("id") and option.get("name")}
        maps[name].update({option["id"].lower(): option["name"] for option in options if option.get("id") and option.get("name")})
    return maps


def field_text(record, field_name, maps):
    raw = (record.get("fields") or {}).get(field_name)
    fmap = maps.get(field_name) or {}
    if isinstance(raw, list):
        return " ".join(field_text({"fields": {field_name: item}}, field_name, maps) for item in raw).strip()
    raw_text = text_value(raw)
    return fmap.get(raw_text, fmap.get(raw_text.lower(), raw_text)).strip()


def first_link_id(value):
    ids = link_ids(value)
    return ids[0] if ids else ""


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row.keys()}) or ["empty"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main():
    inbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/fields?page_size=100")
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    outbound_maps = option_maps(outbound_fields)

    inbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500")
    outbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")

    inbound_by_sku = defaultdict(list)
    for rec in inbound_records:
        fields = rec.get("fields") or {}
        sku_id = first_link_id(fields.get("标准SKU（数据清洗用）")) or first_link_id(fields.get("标准SKU"))
        if not sku_id:
            continue
        inbound_by_sku[sku_id].append(
            {
                "record_id": rec["record_id"],
                "入库ID": text_value(fields.get("入库ID")),
                "标准商品名称": text_value(fields.get("标准商品名称")),
                "入库日期": date_value(fields.get("入库日期")),
                "入库数量": number_value(fields.get("入库数量")),
                "剩余数量": number_value(fields.get("剩余数量")),
                "可售剩余数量": number_value(fields.get("【算】可售剩余数量")),
                "成本": number_value(fields.get("实际单件成本")),
                "成本处理方式": field_text(rec, "成本处理方式", option_maps(inbound_fields)),
                "批次备注": text_value(fields.get("批次备注")),
            }
        )
    for batches in inbound_by_sku.values():
        batches.sort(key=lambda item: (item["入库日期"], item["入库ID"]))

    missing_rows = []
    reason_counts = Counter()
    one_to_one = []

    for rec in outbound_records:
        fields = rec.get("fields") or {}
        if link_ids(fields.get("出库批次")):
            continue

        status = field_text(rec, "【填】库存处理状态", outbound_maps)
        sku_id = text_value(fields.get("出库标准SKU_ID"))
        qty = number_value(fields.get("出库数量"))
        out_date = date_value(fields.get("出库日期"))
        name = text_value(fields.get("商品名称"))
        order_status = field_text(rec, "订单状态", outbound_maps)

        row = {
            "record_id": rec["record_id"],
            "订单明细编号": text_value(fields.get("订单明细编号")),
            "订单编号": text_value(fields.get("订单编号")),
            "商品名称": name,
            "出库数量": qty,
            "出库日期": out_date,
            "库存处理状态": status,
            "订单状态": order_status,
            "出库标准SKU_ID": sku_id,
        }

        if status in CANCEL_OR_NO_DEDUCT:
            reason = "取消/退款/无需扣库，允许不选出库批次"
            candidates = []
        late_exact_candidates = []
        late_multi_candidates = []

        if status in CANCEL_OR_NO_DEDUCT:
            reason = "取消/退款/无需扣库，允许不选出库批次"
            candidates = []
        elif not sku_id:
            reason = "缺少出库标准SKU_ID，无法定位标准SKU"
            candidates = []
        elif qty <= 0:
            reason = "出库数量为空或小于等于0"
            candidates = []
        else:
            all_batches = inbound_by_sku.get(sku_id) or []
            date_ok = [batch for batch in all_batches if not out_date or not batch["入库日期"] or batch["入库日期"] <= out_date]
            enough_available = [batch for batch in date_ok if batch["可售剩余数量"] >= qty]
            enough_remaining = [batch for batch in date_ok if batch["剩余数量"] >= qty]
            any_available = [batch for batch in all_batches if batch["可售剩余数量"] >= qty]
            late_available = [batch for batch in all_batches if batch["可售剩余数量"] >= qty]
            late_exact_candidates = late_available if len(late_available) == 1 else []
            late_multi_candidates = late_available if len(late_available) > 1 else []

            if not all_batches:
                reason = "标准SKU下没有入库批次"
                candidates = []
            elif not date_ok:
                reason = "有同SKU入库批次，但入库日期都晚于出库日期"
                candidates = all_batches
            elif len(enough_available) == 1:
                reason = "可一一匹配：同SKU且日期可用且可售数量足够，仅1个候选批次"
                candidates = enough_available
            elif len(enough_available) > 1:
                reason = "同SKU有多个可用批次，需按FIFO/成本/来源人工确认"
                candidates = enough_available
            elif len(enough_remaining) == 1:
                reason = "有唯一剩余批次但当前可售不足，可能被预占库存占用"
                candidates = enough_remaining
            elif any_available:
                reason = "有可售批次但入库日期晚于出库日期，需确认是否允许跨日期匹配"
                candidates = any_available
            else:
                reason = "同SKU批次存在，但没有足够可售剩余数量，可能需拆分或已超卖"
                candidates = date_ok

        reason_counts[reason] += 1
        row["原因"] = reason
        row["候选批次数"] = len(candidates)
        row["候选入库ID"] = " / ".join(batch["入库ID"] for batch in candidates[:5])
        row["候选可售剩余"] = " / ".join(str(batch["可售剩余数量"]) for batch in candidates[:5])
        row["候选剩余"] = " / ".join(str(batch["剩余数量"]) for batch in candidates[:5])
        row["候选成本"] = " / ".join(str(batch["成本"]) for batch in candidates[:5])
        if late_exact_candidates:
            row["放宽日期后是否唯一"] = "是"
            row["放宽日期候选入库ID"] = late_exact_candidates[0]["入库ID"]
        elif late_multi_candidates:
            row["放宽日期后是否唯一"] = "否，多批次"
            row["放宽日期候选入库ID"] = " / ".join(batch["入库ID"] for batch in late_multi_candidates[:5])
        else:
            row["放宽日期后是否唯一"] = "否"
        missing_rows.append(row)
        if reason.startswith("可一一匹配"):
            one_to_one.append(row)

    out_dir = Path("data/feishu_backups/missing_outbound_batch_audit")
    write_csv(out_dir / "missing_outbound_batches_reasons.csv", missing_rows)
    write_csv(out_dir / "one_to_one_match_candidates.csv", one_to_one)

    print(
        json.dumps(
            {
                "outbound_total": len(outbound_records),
                "missing_true_batch_count": len(missing_rows),
                "reason_counts": dict(reason_counts.most_common()),
                "one_to_one_candidates": len(one_to_one),
                "detail_csv": str(out_dir / "missing_outbound_batches_reasons.csv"),
                "one_to_one_csv": str(out_dir / "one_to_one_match_candidates.csv"),
                "one_to_one_sample": one_to_one[:20],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
