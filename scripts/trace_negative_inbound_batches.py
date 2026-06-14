import csv
import json
from collections import defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND = "tblVxO6jdNT9Q25Z"
OUTBOUND = "tblYdrsbDiXLrkhy"
ORDER = "tblLu9VwlHhUGuMq"
OUT_DIR = Path("data/feishu_backups/flow_health_simulation")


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


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row.keys()}) or ["empty"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main():
    inbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500")
    outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    order_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/fields?page_size=100")
    maps = option_maps(outbound_fields)
    order_maps = option_maps(order_fields)
    if "订单状态" in order_maps:
        maps["订单状态"] = order_maps["订单状态"]

    negative_ids = set()
    inbound_rows = {}
    for record in inbound:
        fields = record.get("fields") or {}
        available = number_value(fields.get("【算】可售剩余数量"))
        remaining = number_value(fields.get("剩余数量"))
        if available < 0 or remaining < 0:
            negative_ids.add(record["record_id"])
            inbound_rows[record["record_id"]] = {
                "入库record_id": record["record_id"],
                "入库ID": text_value(fields.get("入库ID")),
                "标准商品名称": text_value(fields.get("标准商品名称")),
                "入库数量": number_value(fields.get("入库数量")),
                "已出库数量": number_value(fields.get("【算】已出库数量")),
                "已锁定数量": number_value(fields.get("【算】已锁定数量")),
                "可售剩余数量": available,
                "剩余数量": remaining,
            }

    traces = []
    summary_by_batch = defaultdict(lambda: {"扣减": 0.0, "锁定": 0.0, "记录数": 0})
    for record in outbound:
        fields = record.get("fields") or {}
        for batch_id in link_ids(fields.get("出库批次")):
            if batch_id not in negative_ids:
                continue
            row = {
                **inbound_rows[batch_id],
                "出库record_id": record["record_id"],
                "订单明细编号": text_value(fields.get("订单明细编号")),
                "订单状态": field_text(record, "订单状态", maps),
                "库存处理状态": field_text(record, "【填】库存处理状态", maps),
                "商品名称": text_value(fields.get("商品名称")) or text_value(fields.get("商品名称（手动）")),
                "出库数量": number_value(fields.get("出库数量")),
                "有效扣减数量": number_value(fields.get("【算】有效扣减数量")),
                "锁定数量": number_value(fields.get("【算】锁定数量")),
                "批次异常提示": text_value(fields.get("批次异常提示")),
            }
            traces.append(row)
            summary_by_batch[batch_id]["扣减"] += row["有效扣减数量"]
            summary_by_batch[batch_id]["锁定"] += row["锁定数量"]
            summary_by_batch[batch_id]["记录数"] += 1

    batch_summary = []
    for batch_id, totals in summary_by_batch.items():
        batch_summary.append({**inbound_rows[batch_id], **totals})

    write_csv(OUT_DIR / "negative_inbound_batch_traces.csv", traces)
    write_csv(OUT_DIR / "negative_inbound_batch_summary.csv", batch_summary)
    print(
        json.dumps(
            {
                "negative_batches": len(negative_ids),
                "trace_rows": len(traces),
                "trace_csv": str(OUT_DIR / "negative_inbound_batch_traces.csv"),
                "summary_csv": str(OUT_DIR / "negative_inbound_batch_summary.csv"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
