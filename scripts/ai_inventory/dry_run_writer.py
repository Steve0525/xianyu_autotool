from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from .config import COST_METHOD_NORMAL
    from .models import DraftBuildResult
except ImportError:
    from ai_inventory.config import COST_METHOD_NORMAL
    from ai_inventory.models import DraftBuildResult


def build_official_dry_run(build: DraftBuildResult, existing_keys: dict[str, list[str]] | None = None) -> dict[str, Any]:
    existing_keys = existing_keys or {}
    blocking_exceptions = [exc.to_payload() for exc in build.exceptions if exc.blocking]
    task = build.task
    approved = task.review_status == "审核通过"
    already_written = bool(task.official_purchase_record_id) or task.official_write_status == "已写入"
    amount_ok = build.amount_check["ok"]
    quantity_ok = build.quantity_check["ok"]

    idempotency = {
        "task_idempotency_key": task.task_idempotency_key,
        "task_already_written": already_written,
        "existing_purchase_keys": existing_keys.get("purchase", []),
        "existing_inbound_keys": existing_keys.get("inbound", []),
    }

    skip_reasons: list[str] = []
    if not approved:
        skip_reasons.append(f"任务审核状态不是审核通过：{task.review_status}")
    if already_written:
        skip_reasons.append("任务已经关联正式采购记录或写入状态为已写入")
    if blocking_exceptions:
        skip_reasons.append("存在阻断异常")
    if not amount_ok:
        skip_reasons.append("金额校验未通过")
    if not quantity_ok:
        skip_reasons.append("数量校验未通过")

    purchase_payload = build_purchase_payload(build)
    inbound_payloads: list[dict[str, Any]] = []
    sku_links: list[dict[str, Any]] = []
    skipped_drafts: list[dict[str, Any]] = []

    for draft in build.inbound_drafts:
        draft_key = draft["草稿幂等键"]
        if draft.get("正式入库记录"):
            skipped_drafts.append({"draft_key": draft_key, "reason": "已有关联正式入库记录"})
            continue
        if draft_key in existing_keys.get("inbound", []):
            skipped_drafts.append({"draft_key": draft_key, "reason": "草稿幂等键已存在"})
            continue
        if draft.get("审核状态") != "通过":
            skipped_drafts.append({"draft_key": draft_key, "reason": f"草稿审核状态不是通过：{draft.get('审核状态')}"})
            continue
        if not draft.get("推荐SKU"):
            skipped_drafts.append({"draft_key": draft_key, "reason": "缺少推荐SKU"})
            continue
        sku_links.append({"draft_key": draft_key, "sku_record_id": draft["推荐SKU"], "line_no": draft["小票行号"]})
        inbound_payloads.append(build_inbound_payload(task, draft))

    if not inbound_payloads:
        skip_reasons.append("没有可创建的已审核入库草稿")

    can_create = not skip_reasons and bool(inbound_payloads)
    return {
        "mode": "dry-run",
        "can_create_official_records": can_create,
        "summary": {
            "receipt_lines": len(task.items),
            "inbound_drafts": len(build.inbound_drafts),
            "sku_drafts": len(build.sku_drafts),
            "exceptions": len(build.exceptions),
            "official_purchase_records_to_create": 1 if can_create else 0,
            "official_inbound_records_to_create": len(inbound_payloads) if can_create else 0,
            "skipped_drafts": len(skipped_drafts),
        },
        "purchase_payload": purchase_payload if can_create else None,
        "inbound_payloads": inbound_payloads if can_create else [],
        "sku_links": sku_links,
        "idempotency": idempotency,
        "amount_check": build.amount_check,
        "quantity_check": build.quantity_check,
        "blocking_exceptions": blocking_exceptions,
        "skip_reasons": skip_reasons,
        "skipped_drafts": skipped_drafts,
        "draft_payloads": build.to_payload(),
    }


def build_purchase_payload(build: DraftBuildResult) -> dict[str, Any]:
    task = build.task
    return {
        "fields": {
            "活动/快闪店名称": task.activity_name,
            "采购日期": task.purchase_date,
            "商品总数": task.manual_total_quantity if task.manual_total_quantity is not None else task.receipt_total_quantity,
            "AI商品总数": str(task.receipt_total_quantity),
            "采购金额": task.manual_total_amount if task.manual_total_amount is not None else task.receipt_total_amount,
            "AI采购金额": str(task.receipt_total_amount),
            "备注": f"AI任务幂等键: {task.task_idempotency_key}",
        }
    }


def build_inbound_payload(task: Any, draft: dict[str, Any]) -> dict[str, Any]:
    return {
        "idempotency_key": draft["草稿幂等键"],
        "fields": {
            "标准商品名称": draft["标准化商品名称"],
            "货品名称_": draft["AI识别商品名"],
            "标准SKU": [draft["推荐SKU"]],
            "入库数量": draft["入库数量"],
            "成本处理方式": draft.get("成本处理方式") or COST_METHOD_NORMAL,
            "入库日期": task.purchase_date,
            "实际单件成本": draft["单价"],
            "批次备注": draft["批次备注"],
            "关联采购记录": ["<dry-run-purchase-record-id>"],
        },
        "source": {
            "line_no": draft["小票行号"],
            "draft_idempotency_key": draft["草稿幂等键"],
            "sku_match_score": draft["SKU匹配分数"],
            "sku_match_reason": draft["SKU匹配理由"],
        },
    }


def print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))
