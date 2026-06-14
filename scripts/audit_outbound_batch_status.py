import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND = "tblYdrsbDiXLrkhy"
INBOUND = "tblVxO6jdNT9Q25Z"
ORDER = "tblLu9VwlHhUGuMq"


def link_ids(value):
    ids = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                ids.extend(item.get("record_ids") or [])
    elif isinstance(value, dict):
        ids.extend(value.get("record_ids") or [])
    return ids


def num(value):
    if value is None or value == "":
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, list) and value:
        return num(value[0])
    if isinstance(value, dict):
        for key in ("value", "text", "number"):
            if key in value:
                return num(value[key])
    try:
        return float(str(value).replace(",", "").replace("¥", "").replace("￥", "").strip())
    except ValueError:
        return 0.0


def text_value(value):
    if value is None:
        return ""
    if isinstance(value, list):
        return " ".join(text_value(v) for v in value)
    if isinstance(value, dict):
        for key in ("text", "name", "value", "number"):
            if key in value:
                return text_value(value[key])
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def option_maps(fields):
    maps = {}
    for field in fields:
        name = field.get("field_name")
        opts = (field.get("property") or {}).get("options") or []
        m = {}
        for opt in opts:
            if opt.get("id") and opt.get("name"):
                m[opt["id"]] = opt["name"]
                m[opt["id"].lower()] = opt["name"]
        if name and m:
            maps[name] = m
    return maps


def field_text(record, field_name, maps):
    raw = (record.get("fields") or {}).get(field_name)
    fmap = maps.get(field_name) or {}
    if isinstance(raw, list):
        return " ".join(field_text({"fields": {field_name: v}}, field_name, maps) for v in raw).strip()
    text = text_value(raw)
    return fmap.get(text, fmap.get(text.lower(), text)).strip()


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({k for row in rows for k in row.keys()}) or ["record_id"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main():
    outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    inbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500")
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    order_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{ORDER}/fields?page_size=100")
    outbound_maps = option_maps(outbound_fields)
    order_maps = option_maps(order_fields)
    if "订单状态" in order_maps:
        outbound_maps["订单状态"] = order_maps["订单状态"]
    inbound_by_id = {r["record_id"]: r for r in inbound}

    zero_wrong = []
    negative = []
    missing = []
    mismatch = []
    split_needed = []
    no_trace = []

    for rec in outbound:
        rid = rec["record_id"]
        f = rec.get("fields") or {}
        batch_ids = link_ids(f.get("出库批次"))
        remaining = num(f.get("批次剩余数量"))
        qty = num(f.get("出库数量"))
        alert = text_value(f.get("批次异常提示"))
        row_base = {
            "record_id": rid,
            "order": text_value(f.get("订单编号")),
            "name": text_value(f.get("商品名称")),
            "qty": qty,
            "remaining": remaining,
            "alert": alert,
            "cost_basis": field_text(rec, "成本核算口径", outbound_maps),
            "order_status": field_text(rec, "订单状态", outbound_maps),
        }
        if batch_ids and remaining == 0 and alert != "正常":
            zero_wrong.append(row_base)
        if batch_ids and remaining < 0:
            negative.append(row_base)
        if not batch_ids:
            missing.append(row_base)
            status = field_text(rec, "订单状态", outbound_maps)
            basis = field_text(rec, "成本核算口径", outbound_maps)
            if basis == "无需追溯" or any(word in status for word in ["完成", "已发货", "已签收", "已结单", "已关闭"]):
                no_trace.append(row_base)
        if batch_ids and alert == "SKU与出库批次不一致":
            mismatch.append(row_base)
        if not batch_ids and "无足量" in alert:
            split_needed.append(row_base)

    # Split candidates from latest exception export, if available.
    exception_file = Path("data/feishu_backups/historical_outbound_batch_exceptions.csv")
    if exception_file.exists():
        with exception_file.open(encoding="utf-8-sig") as fp:
            for row in csv.DictReader(fp):
                if row.get("reason") == "无足量可用入库批次":
                    split_needed.append(
                        {
                            "record_id": row.get("record_id"),
                            "name": row.get("name"),
                            "qty": row.get("qty"),
                            "reason": "可能需要拆分或人工选择批次",
                            "sku_id": row.get("sku_id"),
                            "out_date": row.get("out_date"),
                        }
                    )

    out_dir = Path("data/feishu_backups/outbound_batch_audit")
    files = {
        "zero_remaining_wrong_alert": zero_wrong,
        "negative_remaining": negative,
        "missing_batch": missing,
        "sku_mismatch": mismatch,
        "split_needed": split_needed,
        "suggest_no_trace": no_trace,
    }
    for name, rows in files.items():
        write_csv(out_dir / f"{name}.csv", rows)

    print(json.dumps({name: len(rows) for name, rows in files.items()}, ensure_ascii=False, indent=2))
    print(str(out_dir))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
