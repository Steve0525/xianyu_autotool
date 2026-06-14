import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND = "tblVxO6jdNT9Q25Z"
OUTBOUND = "tblYdrsbDiXLrkhy"
AUDIT_CSV = Path("data/feishu_backups/missing_outbound_batch_audit/missing_outbound_batches_reasons.csv")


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


def link_ids(value):
    ids = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                ids.extend(item.get("record_ids") or [])
    elif isinstance(value, dict):
        ids.extend(value.get("record_ids") or [])
    return ids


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
    inbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500")
    outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    outbound_by_id = {record["record_id"]: record for record in outbound}

    batches_by_sku = defaultdict(list)
    for record in inbound:
        fields = record.get("fields") or {}
        sku_id = first_link_id(fields.get("标准SKU（数据清洗用）")) or first_link_id(fields.get("标准SKU"))
        if not sku_id:
            continue
        batches_by_sku[sku_id].append(
            {
                "record_id": record["record_id"],
                "入库ID": text_value(fields.get("入库ID")),
                "标准商品名称": text_value(fields.get("标准商品名称")),
                "入库数量": number_value(fields.get("入库数量")),
                "已出库": number_value(fields.get("【算】已出库数量")),
                "已锁定": number_value(fields.get("【算】已锁定数量")),
                "可售": number_value(fields.get("【算】可售剩余数量")),
                "剩余": number_value(fields.get("剩余数量")),
                "成本": number_value(fields.get("实际单件成本")),
            }
        )

    rows = []
    counts = Counter()
    with AUDIT_CSV.open(encoding="utf-8-sig") as fp:
        for old in csv.DictReader(fp):
            record = outbound_by_id.get(old["record_id"])
            if not record:
                continue
            fields = record.get("fields") or {}
            if link_ids(fields.get("出库批次")):
                continue
            sku_id = text_value(fields.get("出库标准SKU_ID"))
            qty = number_value(fields.get("出库数量"))
            batches = batches_by_sku.get(sku_id) or []
            enough = [batch for batch in batches if batch["可售"] >= qty and qty > 0]
            positive = [batch for batch in batches if batch["可售"] > 0]
            total_available = sum(batch["可售"] for batch in batches)
            max_available = max([batch["可售"] for batch in batches] or [0])
            if not sku_id:
                new_reason = "缺少出库标准SKU_ID"
            elif not batches:
                new_reason = "忽略日期后：标准SKU下没有入库批次"
            elif qty <= 0:
                new_reason = "忽略日期后：出库数量为空或<=0"
            elif len(enough) == 1:
                new_reason = "忽略日期后：可直接匹配唯一批次"
            elif len(enough) > 1:
                new_reason = "忽略日期后：有多个足量可售批次，需FIFO/人工规则"
            elif total_available >= qty:
                new_reason = "忽略日期后：总可售足够但单批不足，需要拆分出库明细"
            elif positive:
                new_reason = "忽略日期后：有部分可售但不足本次出库数量"
            else:
                new_reason = "忽略日期后：同SKU所有批次可售为0或负数"
            counts[new_reason] += 1
            rows.append(
                {
                    "record_id": old["record_id"],
                    "订单明细编号": text_value(fields.get("订单明细编号")),
                    "商品名称": text_value(fields.get("商品名称")),
                    "出库数量": qty,
                    "出库标准SKU_ID": sku_id,
                    "旧原因": old.get("原因", ""),
                    "新原因": new_reason,
                    "同SKU入库批次数": len(batches),
                    "可售>0批次数": len(positive),
                    "单批足量候选数": len(enough),
                    "总可售": total_available,
                    "最大单批可售": max_available,
                    "候选入库ID": " / ".join(batch["入库ID"] for batch in enough[:10] or positive[:10]),
                    "候选可售": " / ".join(str(batch["可售"]) for batch in enough[:10] or positive[:10]),
                    "候选成本": " / ".join(str(batch["成本"]) for batch in enough[:10] or positive[:10]),
                }
            )

    out = Path("data/feishu_backups/missing_outbound_batch_audit/recheck_ignore_dates.csv")
    write_csv(out, rows)
    print(json.dumps({"rows": len(rows), "counts": dict(counts.most_common()), "csv": str(out)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
