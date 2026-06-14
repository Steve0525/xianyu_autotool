import csv
import json
import os
from collections import defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND = "tblVxO6jdNT9Q25Z"
OUTBOUND = "tblYdrsbDiXLrkhy"
MISMATCH_CSV = Path(os.environ.get("LEGACY_MISMATCH_CSV", "data/feishu_backups/legacy_cost_batch_audit/rerun_20260526_after_manual_fix/legacy_cost_mismatches.csv"))
OUT_DIR = Path(os.environ.get("LEGACY_MISMATCH_ANALYSIS_DIR", "data/feishu_backups/legacy_cost_batch_audit/rerun_20260526_after_manual_fix/remaining_mismatch_analysis"))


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


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as fp:
        return list(csv.DictReader(fp))


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row.keys()}) or ["empty"]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def norm_cost(value):
    return round(number_value(value), 4)


def main():
    mismatch_rows = read_csv(MISMATCH_CSV)
    inbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500")
    outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    outbound_by_id = {record["record_id"]: record for record in outbound}

    batches_by_sku_cost = defaultdict(list)
    inbound_by_id = {}
    inbound_by_in_id = {}
    for record in inbound:
        fields = record.get("fields") or {}
        sku_ids = link_ids(fields.get("标准SKU（数据清洗用）")) or link_ids(fields.get("标准SKU"))
        sku_id = sku_ids[0] if sku_ids else ""
        batch = {
            "record_id": record["record_id"],
            "入库ID": text_value(fields.get("入库ID")),
            "标准SKU_ID": sku_id,
            "标准商品名称": text_value(fields.get("标准商品名称")),
            "入库数量": number_value(fields.get("入库数量")),
            "实际单件成本": norm_cost(fields.get("实际单件成本")),
            "已出库数量": number_value(fields.get("【算】已出库数量")),
            "已锁定数量": number_value(fields.get("【算】已锁定数量")),
            "可售剩余数量": number_value(fields.get("【算】可售剩余数量")),
            "批次备注": text_value(fields.get("批次备注")),
        }
        inbound_by_id[record["record_id"]] = batch
        inbound_by_in_id[batch["入库ID"]] = batch
        if sku_id:
            batches_by_sku_cost[(sku_id, batch["实际单件成本"])].append(batch)

    # If the row currently consumes the wrong batch, moving it will release that quantity first.
    release_by_batch = defaultdict(float)
    for row in mismatch_rows:
        record = outbound_by_id.get(row["record_id"])
        fields = (record or {}).get("fields") or {}
        qty = number_value(fields.get("出库数量")) or number_value(row.get("出库数量"))
        current_batch_ids = link_ids(fields.get("出库批次"))
        current_batch = current_batch_ids[0] if current_batch_ids else row.get("当前出库批次", "")
        desired_cost = norm_cost(row.get("旧单位成本"))
        sku_id = row.get("出库标准SKU_ID", "")
        current = inbound_by_id.get(current_batch)
        if current and (current["标准SKU_ID"], current["实际单件成本"]) != (sku_id, desired_cost):
            release_by_batch[current_batch] += qty

    analysis = []
    split_plan = []
    direct_plan = []
    unresolved = []
    for row in mismatch_rows:
        record = outbound_by_id.get(row["record_id"])
        fields = (record or {}).get("fields") or {}
        qty = number_value(fields.get("出库数量")) or number_value(row.get("出库数量"))
        sku_id = row.get("出库标准SKU_ID", "")
        desired_cost = norm_cost(row.get("旧单位成本"))
        current_batch_ids = link_ids(fields.get("出库批次"))
        current_batch = current_batch_ids[0] if current_batch_ids else row.get("当前出库批次", "")
        candidates = []
        for batch in batches_by_sku_cost.get((sku_id, desired_cost), []):
            effective_available = batch["可售剩余数量"] + release_by_batch.get(batch["record_id"], 0.0)
            candidates.append({**batch, "修正可用数量": effective_available})
        candidates.sort(key=lambda item: (-item["修正可用数量"], item["入库ID"]))

        direct = [item for item in candidates if item["修正可用数量"] >= qty - 1e-9]
        if abs(number_value(row.get("成本差异_当前减旧"))) < 0.01:
            action = "已一致"
        elif direct:
            action = "可直接换批次"
            direct_plan.append(
                {
                    **row,
                    "建议出库批次": direct[0]["record_id"],
                    "建议入库ID": direct[0]["入库ID"],
                    "建议批次成本": direct[0]["实际单件成本"],
                    "候选修正可用数量": direct[0]["修正可用数量"],
                }
            )
        else:
            remaining = qty
            parts = []
            for item in candidates:
                take = min(remaining, max(item["修正可用数量"], 0.0))
                if take > 0:
                    parts.append((item, take))
                    remaining -= take
                if remaining <= 1e-9:
                    break
            if parts and remaining <= 1e-9:
                action = "需要拆分到多个批次"
                for index, (batch, take) in enumerate(parts, start=1):
                    split_plan.append(
                        {
                            **row,
                            "拆分序号": index,
                            "拆分数量": take,
                            "建议出库批次": batch["record_id"],
                            "建议入库ID": batch["入库ID"],
                            "建议批次成本": batch["实际单件成本"],
                            "候选修正可用数量": batch["修正可用数量"],
                        }
                    )
            else:
                action = "无法通过同SKU同旧成本批次解决"
                unresolved.append(
                    {
                        **row,
                        "候选批次": " / ".join(f"{item['入库ID']}:{item['修正可用数量']}" for item in candidates[:20]),
                        "缺口数量": remaining,
                    }
                )

        analysis.append(
            {
                **row,
                "建议动作": action,
                "候选批次": " / ".join(
                    f"{item['入库ID']}|成本{item['实际单件成本']}|可用{item['修正可用数量']}|备注{item['批次备注']}"
                    for item in candidates[:20]
                ),
            }
        )

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    write_csv(OUT_DIR / "remaining_mismatch_analysis.csv", analysis)
    write_csv(OUT_DIR / "direct_reassign_plan.csv", direct_plan)
    write_csv(OUT_DIR / "split_reassign_plan.csv", split_plan)
    write_csv(OUT_DIR / "unresolved.csv", unresolved)
    summary = {
        "mismatch_rows": len(mismatch_rows),
        "direct_reassign_rows": len(direct_plan),
        "split_source_rows": len({row["record_id"] for row in split_plan}),
        "split_created_rows_needed": len(split_plan),
        "unresolved_rows": len(unresolved),
        "files": {
            "analysis": str(OUT_DIR / "remaining_mismatch_analysis.csv"),
            "direct": str(OUT_DIR / "direct_reassign_plan.csv"),
            "split": str(OUT_DIR / "split_reassign_plan.csv"),
            "unresolved": str(OUT_DIR / "unresolved.csv"),
        },
    }
    (OUT_DIR / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
