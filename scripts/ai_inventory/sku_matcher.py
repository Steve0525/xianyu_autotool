from __future__ import annotations

import difflib
import json
import re
import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from .config import APP_TOKEN, OFFICIAL_TABLES
    from .models import ReceiptItem, SkuCandidate, SkuMatchResult, SkuRecord
except ImportError:
    from ai_inventory.config import APP_TOKEN, OFFICIAL_TABLES
    from ai_inventory.models import ReceiptItem, SkuCandidate, SkuMatchResult, SkuRecord


def normalize_text(value: str) -> str:
    text = (value or "").strip().lower()
    text = re.sub(r"[\s_\-（）()【】\[\]「」『』]+", "", text)
    return text


def is_blank(value: str) -> bool:
    return not normalize_text(value)


def semantic_similarity(left: str, right: str) -> float:
    a = normalize_text(left)
    b = normalize_text(right)
    if not a or not b:
        return 0.0
    if a in b or b in a:
        return 0.9
    return difflib.SequenceMatcher(None, a, b).ratio()


def conflict(left: str, right: str) -> bool:
    return not is_blank(left) and not is_blank(right) and normalize_text(left) != normalize_text(right)


class SkuMatcher:
    def __init__(self, sku_records: list[SkuRecord]):
        self.sku_records = sku_records

    def match(self, item: ReceiptItem, task_activity_name: str = "") -> SkuMatchResult:
        candidates = [self.score(item, sku, task_activity_name) for sku in self.sku_records]
        candidates.sort(key=lambda candidate: candidate.score, reverse=True)
        visible_candidates = [candidate for candidate in candidates if candidate.score > 0][:10]
        top = candidates[0] if candidates else None
        second = candidates[1] if len(candidates) > 1 else None
        top_score = top.score if top else 0
        second_score = second.score if second else 0
        close_qualified = [candidate for candidate in candidates if candidate.score >= 60 and top_score - candidate.score < 15]

        if len(close_qualified) >= 2:
            status = "多候选异常"
        elif top_score >= 85 and top_score - second_score >= 15:
            status = "高置信唯一"
        elif 60 <= top_score <= 84 or (top_score >= 85 and top_score - second_score < 15):
            status = "中置信复核"
        else:
            status = "低置信新品"

        recommended = top if status in {"高置信唯一", "中置信复核"} and top_score > 0 else None
        reason = "；".join((top.reasons + top.penalties) if top else ["未找到候选SKU"])
        return SkuMatchResult(recommended, visible_candidates, top_score, status, reason)

    def score(self, item: ReceiptItem, sku: SkuRecord, task_activity_name: str = "") -> SkuCandidate:
        score = 0
        reasons: list[str] = []
        penalties: list[str] = []
        activity = item_activity(item, task_activity_name)

        if item.barcode and sku.barcode and normalize_text(item.barcode) == normalize_text(sku.barcode):
            score += 100
            reasons.append("商品条码完全一致 +100")

        if item.normalized_name and normalize_text(item.normalized_name) == normalize_text(sku.name):
            score += 45
            reasons.append("标准化商品名称完全一致 +45")

        if activity and sku.activity_name and normalize_text(activity) == normalize_text(sku.activity_name):
            score += 20
            reasons.append("活动/快闪店名称一致 +20")

        if item.character and sku.character and normalize_text(item.character) == normalize_text(sku.character):
            score += 15
            reasons.append("角色一致 +15")

        if item.goods_type and sku.goods_type and normalize_text(item.goods_type) == normalize_text(sku.goods_type):
            score += 10
            reasons.append("货品类型一致 +10")

        if activity and sku.activity_name and normalize_text(activity) == normalize_text(sku.activity_name):
            similarity = semantic_similarity(item.normalized_name or item.recognized_name, sku.name)
            if similarity >= 0.55:
                semantic_points = min(35, max(20, round(similarity * 35)))
                score += semantic_points
                reasons.append(f"活动一致且名称语义相似 {similarity:.2f} +{semantic_points}")

        if item.ip and sku.ip and normalize_text(item.ip) == normalize_text(sku.ip):
            score += 8
            reasons.append("IP一致 +8")

        if sku.status == "已合并停用":
            score -= 80
            penalties.append("SKU状态为已合并停用 -80")
        if conflict(activity, sku.activity_name):
            score -= 25
            penalties.append("活动冲突 -25")
        if conflict(item.character, sku.character):
            score -= 20
            penalties.append("角色明确冲突 -20")
        if conflict(item.goods_type, sku.goods_type):
            score -= 15
            penalties.append("货品类型明确冲突 -15")

        # IP + role is intentionally weak evidence. Keep it below high confidence.
        if reasons == ["角色一致 +15", "IP一致 +8"]:
            score = min(score, 59)
            penalties.append("仅IP+角色弱匹配，不能推成高置信")

        return SkuCandidate(sku=sku, score=min(100, max(score, 0)), reasons=reasons, penalties=penalties)


def item_activity(item: ReceiptItem, task_activity_name: str) -> str:
    return task_activity_name


def sku_records_from_fixture(data: dict[str, Any]) -> list[SkuRecord]:
    return [SkuRecord.from_dict(row) for row in data.get("sku_records", [])]


def load_live_sku_records() -> list[SkuRecord]:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from feishu_common import all_pages

    rows = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OFFICIAL_TABLES.sku}/records?page_size=500")
    records: list[SkuRecord] = []
    for row in rows:
        fields = row.get("fields") or {}
        records.append(
            SkuRecord.from_dict(
                {
                    "record_id": row.get("record_id", ""),
                    "货品名称": value_text(fields.get("货品名称")),
                    "活动/快闪店名称": value_text(fields.get("活动/快闪店名称")),
                    "角色": value_text(fields.get("角色")),
                    "货品类型": value_text(fields.get("货品类型")),
                    "所属IP": value_text(fields.get("所属IP")),
                    "商品条码": value_text(fields.get("商品条码")),
                    "SKU状态": value_text(fields.get("SKU状态")),
                }
            )
        )
    return records


def value_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return " ".join(value_text(item) for item in value).strip()
    if isinstance(value, dict):
        for key in ("text", "name", "value", "number"):
            if key in value:
                return value_text(value[key])
        return json.dumps(value, ensure_ascii=False)
    return str(value).strip()
