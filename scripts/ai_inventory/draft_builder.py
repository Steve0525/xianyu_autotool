from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from .config import COST_METHOD_NORMAL, COST_METHOD_PENDING
    from .models import BlockingException, DraftBuildResult, PurchaseTaskInput
    from .sku_matcher import SkuMatcher
except ImportError:
    from ai_inventory.config import COST_METHOD_NORMAL, COST_METHOD_PENDING
    from ai_inventory.models import BlockingException, DraftBuildResult, PurchaseTaskInput
    from ai_inventory.sku_matcher import SkuMatcher


def build_drafts(task: PurchaseTaskInput, matcher: SkuMatcher) -> DraftBuildResult:
    inbound_drafts: list[dict[str, Any]] = []
    sku_drafts: list[dict[str, Any]] = []
    exceptions: list[BlockingException] = []

    for item in task.items:
        match = matcher.match(item, task.activity_name)
        draft_key = make_draft_key(task, item.line_no, item.normalized_name, item.quantity, item.line_amount)
        recommended = match.recommended_sku.sku.record_id if match.recommended_sku else ""
        candidate_ids = [candidate.sku.record_id for candidate in match.candidates]
        audit_status = "待审核"
        if match.status == "低置信新品":
            audit_status = "需补充SKU"
            sku_drafts.append(
                {
                    "关联AI任务": task.task_record_id,
                    "草稿幂等键": f"sku:{draft_key}",
                    "AI识别商品名": item.recognized_name,
                    "标准化商品名称": item.normalized_name,
                    "活动/快闪店名称": task.activity_name,
                    "角色": item.character,
                    "所属IP": item.ip,
                    "货品类型": item.goods_type,
                    "商品条码": item.barcode,
                    "SKU匹配分数": match.score,
                    "SKU匹配理由": match.reason,
                    "审核状态": "待审核",
                }
            )
        elif match.status == "多候选异常":
            audit_status = "需人工确认SKU"
            exceptions.append(
                BlockingException(
                    exception_type="SKU多候选",
                    severity="阻断",
                    line_no=item.line_no,
                    message=f"小票行 {item.line_no} 有多个接近SKU候选：{', '.join(candidate_ids[:5])}",
                )
            )

        inbound_drafts.append(
            {
                "关联AI任务": task.task_record_id,
                "小票行号": item.line_no,
                "AI识别原文": item.raw_text,
                "AI识别商品名": item.recognized_name,
                "标准化商品名称": item.normalized_name,
                "活动/快闪店名称": task.activity_name,
                "角色": item.character,
                "所属IP": item.ip,
                "货品类型": item.goods_type,
                "商品条码": item.barcode,
                "SKU候选": candidate_ids,
                "推荐SKU": recommended,
                "SKU匹配分数": match.score,
                "SKU匹配状态": match.status,
                "SKU匹配理由": match.reason,
                "入库数量": item.quantity,
                "单价": item.unit_price,
                "小计金额": item.line_amount,
                "成本处理方式": COST_METHOD_NORMAL if item.unit_price > 0 else COST_METHOD_PENDING,
                "批次备注": f"AI小票行{item.line_no}: {item.raw_text}",
                "草稿幂等键": draft_key,
                "审核状态": audit_status,
                "写入状态": "未写入",
                "正式入库记录": "",
            }
        )

    amount_check = check_amount(task)
    quantity_check = check_quantity(task)
    if not amount_check["ok"]:
        exceptions.append(
            BlockingException(
                exception_type="小票总额不一致",
                severity="阻断",
                message=f"草稿小计 {amount_check['items_total']} 与确认/识别总额 {amount_check['expected_total']} 不一致",
            )
        )
    if not quantity_check["ok"]:
        exceptions.append(
            BlockingException(
                exception_type="小票数量不一致",
                severity="阻断",
                message=f"草稿数量 {quantity_check['items_total']} 与确认/识别总数 {quantity_check['expected_total']} 不一致",
            )
        )

    return DraftBuildResult(task, inbound_drafts, sku_drafts, exceptions, amount_check, quantity_check)


def make_draft_key(task: PurchaseTaskInput, line_no: int, normalized_name: str, quantity: float, amount: float) -> str:
    base = task.task_idempotency_key or f"{task.purchase_date}:{task.activity_name}"
    return f"{base}:line:{line_no}:{normalized_name}:{quantity:g}:{amount:.2f}"


def check_amount(task: PurchaseTaskInput) -> dict[str, Any]:
    items_total = round(sum(item.line_amount for item in task.items), 2)
    expected = task.manual_total_amount if task.manual_total_amount is not None else task.receipt_total_amount
    expected = round(float(expected or 0), 2)
    return {
        "ok": abs(items_total - expected) <= 0.01,
        "items_total": items_total,
        "expected_total": expected,
        "difference": round(items_total - expected, 2),
    }


def check_quantity(task: PurchaseTaskInput) -> dict[str, Any]:
    items_total = round(sum(item.quantity for item in task.items), 4)
    expected = task.manual_total_quantity if task.manual_total_quantity is not None else task.receipt_total_quantity
    expected = round(float(expected or 0), 4)
    return {
        "ok": abs(items_total - expected) <= 0.0001,
        "items_total": items_total,
        "expected_total": expected,
        "difference": round(items_total - expected, 4),
    }


def load_fixture(path: str | Path) -> tuple[PurchaseTaskInput, dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    task_data = data.get("ai_result", data)
    return PurchaseTaskInput.from_dict(task_data), data
