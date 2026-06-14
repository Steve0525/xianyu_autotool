import csv
import json
import os
from collections import defaultdict
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND = "tblVxO6jdNT9Q25Z"
OUTBOUND = "tblYdrsbDiXLrkhy"
AUDIT_CSV = Path(os.environ.get("LEGACY_REASSIGN_AUDIT_CSV", "data/feishu_backups/legacy_cost_batch_audit/legacy_cost_vs_current_batches_all.csv"))
OUT_DIR = Path(os.environ.get("LEGACY_REASSIGN_OUT_DIR", "data/feishu_backups/legacy_cost_batch_audit/reassign_proposal"))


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


def norm_cost(value):
    return round(float(value or 0), 4)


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


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    audit = read_csv(AUDIT_CSV)
    inbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500")
    outbound = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")

    outbound_by_id = {record["record_id"]: record for record in outbound}

    batches_by_sku_cost = defaultdict(list)
    batch_capacity = {}
    for record in inbound:
        fields = record.get("fields") or {}
        sku_ids = link_ids(fields.get("标准SKU（数据清洗用）"))
        sku_id = sku_ids[0] if sku_ids else ""
        if not sku_id:
            continue
        cost = norm_cost(number_value(fields.get("实际单件成本")))
        qty = number_value(fields.get("入库数量"))
        if qty <= 0:
            continue
        batch = {
            "batch_record_id": record["record_id"],
            "入库ID": text_value(fields.get("入库ID")),
            "sku_id": sku_id,
            "cost": cost,
            "capacity": qty,
            "remaining": qty,
        }
        batches_by_sku_cost[(sku_id, cost)].append(batch)
        batch_capacity[record["record_id"]] = qty

    for batches in batches_by_sku_cost.values():
        # Prefer keeping larger batches for larger demands by sorting later with best-fit.
        batches.sort(key=lambda item: (item["capacity"], item["入库ID"], item["batch_record_id"]))

    demands = []
    skipped = []
    for row in audit:
        if not row.get("旧单位成本"):
            skipped.append({**row, "跳过原因": "旧备份无对应成本"})
            continue
        record_id = row["record_id"]
        fields = (outbound_by_id.get(record_id) or {}).get("fields") or {}
        qty = number_value(fields.get("出库数量")) or number_value(row.get("出库数量"))
        sku_id = row.get("出库标准SKU_ID", "")
        desired_cost = norm_cost(row.get("旧单位成本"))
        current_batch = row.get("当前出库批次", "")
        current_cost = norm_cost(row.get("当前批次成本"))
        demands.append(
            {
                **row,
                "qty": qty,
                "desired_cost_norm": desired_cost,
                "current_cost_norm": current_cost,
                "current_batch": current_batch,
                "sku_id": sku_id,
            }
        )

    # First reserve rows already on a correct cost batch, so repairs cannot steal them.
    correct = [row for row in demands if abs(row["current_cost_norm"] - row["desired_cost_norm"]) < 0.0001 and row["current_batch"]]
    incorrect = [row for row in demands if not (abs(row["current_cost_norm"] - row["desired_cost_norm"]) < 0.0001 and row["current_batch"])]

    reservations = []
    over_reserved = []
    by_current_batch = defaultdict(float)
    for row in correct:
        by_current_batch[row["current_batch"]] += row["qty"]
    for batch_id, used in by_current_batch.items():
        cap = batch_capacity.get(batch_id, 0.0)
        if batch_id in batch_capacity:
            # Find the batch object and reduce remaining.
            found = False
            for batches in batches_by_sku_cost.values():
                for batch in batches:
                    if batch["batch_record_id"] == batch_id:
                        batch["remaining"] -= used
                        found = True
                        reservations.append({"batch_record_id": batch_id, "reserved_qty": used, "capacity": cap, "remaining_after": batch["remaining"]})
                        if batch["remaining"] < -1e-9:
                            over_reserved.append({"batch_record_id": batch_id, "reserved_qty": used, "capacity": cap})
                        break
                if found:
                    break

    # Repair larger rows first, then more expensive deltas first.
    incorrect.sort(key=lambda row: (-row["qty"], -abs(number_value(row.get("成本差异_当前减旧"))), row.get("订单明细编号", "")))

    proposals = []
    unresolved = []
    for row in incorrect:
        key = (row["sku_id"], row["desired_cost_norm"])
        candidates = [batch for batch in batches_by_sku_cost.get(key, []) if batch["remaining"] >= row["qty"] - 1e-9]
        if not candidates:
            unresolved.append(
                {
                    **row,
                    "未解决原因": "没有足够容量的同SKU同旧成本批次",
                    "同成本候选剩余": " / ".join(
                        f"{batch['入库ID']}:{batch['remaining']}" for batch in batches_by_sku_cost.get(key, [])[:20]
                    ),
                }
            )
            continue
        # Best fit within exact cost.
        batch = sorted(candidates, key=lambda item: (item["remaining"] - row["qty"], item["capacity"], item["入库ID"]))[0]
        batch["remaining"] -= row["qty"]
        action = "不变" if row["current_batch"] == batch["batch_record_id"] else "改批次"
        proposals.append(
            {
                **row,
                "建议操作": action,
                "建议出库批次": batch["batch_record_id"],
                "建议入库ID": batch["入库ID"],
                "建议批次成本": batch["cost"],
                "建议后行成本": row["qty"] * batch["cost"],
                "建议后成本差异": row["qty"] * batch["cost"] - row["qty"] * row["desired_cost_norm"],
                "批次剩余_分配后": batch["remaining"],
            }
        )

    all_rows = []
    for row in correct:
        all_rows.append(
            {
                **row,
                "建议操作": "保持原批次",
                "建议出库批次": row["current_batch"],
                "建议入库ID": row.get("当前入库ID", ""),
                "建议批次成本": row["desired_cost_norm"],
                "建议后行成本": row["qty"] * row["desired_cost_norm"],
                "建议后成本差异": 0.0,
            }
        )
    all_rows.extend(proposals)

    changed = [row for row in proposals if row["建议操作"] == "改批次"]
    write_csv(OUT_DIR / "legacy_cost_reassign_all.csv", all_rows)
    write_csv(OUT_DIR / "legacy_cost_reassign_changes.csv", changed)
    write_csv(OUT_DIR / "legacy_cost_reassign_unresolved.csv", unresolved)
    write_csv(OUT_DIR / "legacy_cost_reassign_reservations.csv", reservations)
    write_csv(OUT_DIR / "legacy_cost_reassign_over_reserved.csv", over_reserved)

    summary = {
        "demands_with_legacy_cost": len(demands),
        "already_correct_reserved": len(correct),
        "incorrect_to_repair": len(incorrect),
        "proposed_repaired": len(proposals),
        "changed_batches": len(changed),
        "unresolved": len(unresolved),
        "over_reserved_correct_batches": len(over_reserved),
        "delta_before_sum": sum(number_value(row.get("成本差异_当前减旧")) for row in demands),
        "delta_after_sum_for_changed_and_correct": sum(number_value(row.get("建议后成本差异")) for row in all_rows),
        "files": {
            "changes": str(OUT_DIR / "legacy_cost_reassign_changes.csv"),
            "unresolved": str(OUT_DIR / "legacy_cost_reassign_unresolved.csv"),
            "all": str(OUT_DIR / "legacy_cost_reassign_all.csv"),
        },
    }
    (OUT_DIR / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
