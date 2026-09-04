from __future__ import annotations

import os
from dataclasses import dataclass


APP_TOKEN = os.getenv("FEISHU_APP_TOKEN", "JElebigu2atvS1sWqslc20oGnSe")


@dataclass(frozen=True)
class OfficialTables:
    purchase: str = "tblK0TfcMIFvA9s9"
    sku: str = "tblEuHjWUyEMAlmP"
    inbound: str = "tblVxO6jdNT9Q25Z"


@dataclass(frozen=True)
class AiTables:
    task: str = os.getenv("FEISHU_AI_TASK_TABLE_ID", "")
    inbound_draft: str = os.getenv("FEISHU_AI_INBOUND_DRAFT_TABLE_ID", "")
    sku_draft: str = os.getenv("FEISHU_AI_SKU_DRAFT_TABLE_ID", "")
    exception: str = os.getenv("FEISHU_AI_EXCEPTION_TABLE_ID", "")


OFFICIAL_TABLES = OfficialTables()
AI_TABLES = AiTables()


PURCHASE_FIELD_NAMES = {
    "activity_name": "活动/快闪店名称",
    "purchase_date": "采购日期",
    "receipt_attachment": "小票",
    "total_quantity": "商品总数",
    "ai_total_quantity": "AI商品总数",
    "purchase_amount": "采购金额",
    "ai_purchase_amount": "AI采购金额",
    "note": "备注",
}


SKU_FIELD_NAMES = {
    "sku_no": "货品编号(引）",
    "name": "货品名称",
    "activity_name": "活动/快闪店名称",
    "character": "角色",
    "official_price": "官方售价（元）",
    "photo": "货品照片",
    "goods_type": "货品类型",
    "category": "分类",
    "ip": "所属IP",
    "barcode": "商品条码",
    "status": "SKU状态",
}


INBOUND_FIELD_NAMES = {
    "standard_name": "标准商品名称",
    "raw_name": "货品名称_",
    "standard_sku": "标准SKU",
    "quantity": "入库数量",
    "purchase_link": "关联采购记录",
    "cost_method": "成本处理方式",
    "inbound_date": "入库日期",
    "unit_cost": "实际单件成本",
    "batch_note": "批次备注",
}


COST_METHOD_NORMAL = "正常采购"
COST_METHOD_ZERO_GIFT = "满赠0成本"
COST_METHOD_ALLOCATED_GIFT = "满赠分摊成本"
COST_METHOD_PENDING = "成本待核对"

