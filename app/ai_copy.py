from __future__ import annotations

from dataclasses import dataclass
from string import Formatter
from typing import Any


DEFAULT_TEMPLATES = {
    "xianyu_title": "现货直拍 {ip_name} {character_name} {event_name} {product_type} {name} 二次元代购",
    "description": """【{sale_mode}】{name}
IP：{ip_name_or_default}
角色：{character_name_or_default}
活动：{event_name_or_default}
货品类型：{product_type}
分类：{category}
可选名称/角色：{name_list}
库存：{stock} 件
备注：{remark}

支持现货直拍，预售商品请先确认批次、到货时间和角色。
默认包邮，可自选角色的商品请下单备注。""",
    "after_sale": """售后说明：
1. 官瑕默认不退不换，完美主义请谨慎拍。
2. 拆封、使用、影响二次销售后不支持无理由退换。
3. 到货请及时开箱验货，如有运输损坏请保留完整开箱视频和面单。""",
    "shipping_note": """发货说明：
1. 默认包邮，按实际情况选择快递。
2. 现货一般按付款顺序发出，预售按到货批次发出。
3. 合并发货、指定角色、指定快递请先私信确认。""",
}


TEMPLATE_VARIABLES = [
    "name",
    "ip_name",
    "character_name",
    "event_name",
    "name_variants",
    "name_list",
    "product_type",
    "category",
    "remark",
    "cost_price",
    "stock",
    "sale_mode",
    "ip_name_or_default",
    "character_name_or_default",
    "event_name_or_default",
]


@dataclass
class CopyInput:
    name: str
    ip_name: str = ""
    character_name: str = ""
    event_name: str = ""
    name_variants: str = ""
    product_type: str = ""
    category: str = ""
    remark: str = ""
    cost_price: float = 0
    stock: int = 1


def generate_copy(data: CopyInput, templates: dict[str, str] | None = None) -> dict[str, str]:
    templates = templates or DEFAULT_TEMPLATES
    values = build_values(data)
    title = render_template(templates.get("xianyu_title", DEFAULT_TEMPLATES["xianyu_title"]), values)
    description = render_template(templates.get("description", DEFAULT_TEMPLATES["description"]), values)
    after_sale = render_template(templates.get("after_sale", DEFAULT_TEMPLATES["after_sale"]), values)
    shipping = render_template(templates.get("shipping_note", DEFAULT_TEMPLATES["shipping_note"]), values)

    return {
        "xianyu_title": normalize_spaces(title)[:60],
        "description": cleanup_text(description),
        "after_sale": cleanup_text(after_sale),
        "shipping_note": cleanup_text(shipping),
    }


def build_values(data: CopyInput) -> dict[str, Any]:
    name = data.name.strip()
    ip_name = data.ip_name.strip()
    character_name = data.character_name.strip()
    event_name = data.event_name.strip()
    name_variants = data.name_variants.strip()
    product_type = data.product_type.strip()
    category = data.category.strip()
    remark = data.remark.strip()
    stock = max(int(data.stock or 0), 0)
    variant_items = [line.strip() for line in name_variants.splitlines() if line.strip()]
    return {
        "name": name,
        "ip_name": ip_name,
        "character_name": character_name,
        "event_name": event_name,
        "name_variants": name_variants,
        "name_list": "、".join(variant_items) if variant_items else (character_name or name),
        "product_type": product_type,
        "category": category,
        "remark": remark,
        "cost_price": data.cost_price,
        "stock": stock,
        "sale_mode": "现货直拍" if stock > 0 else "预售可拍",
        "ip_name_or_default": ip_name or "二次元周边",
        "character_name_or_default": character_name or "可自选角色，请拍前备注或私信确认",
        "event_name_or_default": event_name or "同系列/同活动可咨询",
    }


def render_template(template: str, values: dict[str, Any]) -> str:
    safe_values = SafeDict(values)
    used_fields = {
        field_name
        for _, field_name, _, _ in Formatter().parse(template)
        if field_name
    }
    for field in used_fields:
        safe_values.setdefault(field, "")
    return template.format_map(safe_values)


def normalize_spaces(text: str) -> str:
    return " ".join(text.split())


def cleanup_text(text: str) -> str:
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").split("\n")]
    return "\n".join(lines).strip()


class SafeDict(dict[str, Any]):
    def __missing__(self, key: str) -> str:
        return ""
