from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class ReceiptItem:
    line_no: int
    raw_text: str
    recognized_name: str
    normalized_name: str
    character: str = ""
    ip: str = ""
    goods_type: str = ""
    barcode: str = ""
    quantity: float = 0.0
    unit_price: float = 0.0
    line_amount: float = 0.0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReceiptItem":
        return cls(
            line_no=int(data.get("line_no") or 0),
            raw_text=str(data.get("raw_text") or ""),
            recognized_name=str(data.get("recognized_name") or ""),
            normalized_name=str(data.get("normalized_name") or data.get("recognized_name") or ""),
            character=str(data.get("character") or ""),
            ip=str(data.get("ip") or ""),
            goods_type=str(data.get("goods_type") or ""),
            barcode=str(data.get("barcode") or ""),
            quantity=float(data.get("quantity") or 0),
            unit_price=float(data.get("unit_price") or 0),
            line_amount=float(data.get("line_amount") or 0),
        )


@dataclass
class PurchaseTaskInput:
    task_type: str
    purchase_date: str
    activity_name: str
    receipt_total_amount: float
    receipt_total_quantity: float
    items: list[ReceiptItem]
    task_idempotency_key: str = ""
    task_record_id: str = ""
    review_status: str = "审核通过"
    official_write_status: str = "未写入"
    official_purchase_record_id: str = ""
    manual_total_amount: float | None = None
    manual_total_quantity: float | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PurchaseTaskInput":
        items = [ReceiptItem.from_dict(item) for item in data.get("items", [])]
        return cls(
            task_type=str(data.get("task_type") or "采购入库"),
            purchase_date=str(data.get("purchase_date") or ""),
            activity_name=str(data.get("activity_name") or ""),
            receipt_total_amount=float(data.get("receipt_total_amount") or 0),
            receipt_total_quantity=float(data.get("receipt_total_quantity") or 0),
            items=items,
            task_idempotency_key=str(data.get("task_idempotency_key") or ""),
            task_record_id=str(data.get("task_record_id") or ""),
            review_status=str(data.get("review_status") or "审核通过"),
            official_write_status=str(data.get("official_write_status") or "未写入"),
            official_purchase_record_id=str(data.get("official_purchase_record_id") or ""),
            manual_total_amount=optional_float(data.get("manual_total_amount")),
            manual_total_quantity=optional_float(data.get("manual_total_quantity")),
        )


@dataclass
class SkuRecord:
    record_id: str
    name: str
    activity_name: str = ""
    character: str = ""
    goods_type: str = ""
    ip: str = ""
    barcode: str = ""
    status: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SkuRecord":
        return cls(
            record_id=str(data.get("record_id") or ""),
            name=str(data.get("name") or data.get("货品名称") or ""),
            activity_name=str(data.get("activity_name") or data.get("活动/快闪店名称") or ""),
            character=str(data.get("character") or data.get("角色") or ""),
            goods_type=str(data.get("goods_type") or data.get("货品类型") or ""),
            ip=str(data.get("ip") or data.get("所属IP") or ""),
            barcode=str(data.get("barcode") or data.get("商品条码") or ""),
            status=str(data.get("status") or data.get("SKU状态") or ""),
        )


@dataclass
class SkuCandidate:
    sku: SkuRecord
    score: int
    reasons: list[str] = field(default_factory=list)
    penalties: list[str] = field(default_factory=list)

    def to_payload(self) -> dict[str, Any]:
        return {
            "record_id": self.sku.record_id,
            "name": self.sku.name,
            "activity_name": self.sku.activity_name,
            "character": self.sku.character,
            "goods_type": self.sku.goods_type,
            "ip": self.sku.ip,
            "barcode": self.sku.barcode,
            "status": self.sku.status,
            "score": self.score,
            "reasons": self.reasons,
            "penalties": self.penalties,
        }


@dataclass
class SkuMatchResult:
    recommended_sku: SkuCandidate | None
    candidates: list[SkuCandidate]
    score: int
    status: str
    reason: str

    def to_payload(self) -> dict[str, Any]:
        return {
            "recommended_sku": self.recommended_sku.to_payload() if self.recommended_sku else None,
            "candidates": [candidate.to_payload() for candidate in self.candidates],
            "score": self.score,
            "status": self.status,
            "reason": self.reason,
        }


@dataclass
class BlockingException:
    exception_type: str
    severity: str
    message: str
    line_no: int | None = None
    blocking: bool = True

    def to_payload(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DraftBuildResult:
    task: PurchaseTaskInput
    inbound_drafts: list[dict[str, Any]]
    sku_drafts: list[dict[str, Any]]
    exceptions: list[BlockingException]
    amount_check: dict[str, Any]
    quantity_check: dict[str, Any]

    def to_payload(self) -> dict[str, Any]:
        return {
            "task": asdict(self.task),
            "inbound_drafts": self.inbound_drafts,
            "sku_drafts": self.sku_drafts,
            "exceptions": [exception.to_payload() for exception in self.exceptions],
            "amount_check": self.amount_check,
            "quantity_check": self.quantity_check,
        }


def optional_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    return float(value)

