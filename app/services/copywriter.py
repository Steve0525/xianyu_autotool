from __future__ import annotations

from typing import Any

from app.ai_copy import CopyInput, generate_copy


def generate_xianyu_copy(product: dict[str, Any], templates: dict[str, str] | None = None) -> dict[str, str]:
    """Generate Xianyu copy through Feishu assistant when available.

    TODO: Wire this function to the Feishu assistant API. For now it returns a
    deterministic template-based draft so the editing and adoption workflow can run.
    """
    if templates:
        copy = generate_copy(
            CopyInput(
                name=clean(product.get("name")),
                ip_name=clean(product.get("ip_name")),
                character_name=clean(product.get("character_name")),
                event_name=clean(product.get("event_name")),
                name_variants=clean(product.get("name_variants")),
                product_type=clean(product.get("product_type")),
                category=clean(product.get("category")),
                remark=clean(product.get("remark")),
                cost_price=float(product.get("cost_price") or 0),
                stock=int(product.get("stock") or 0),
            ),
            templates,
        )
        return {
            "ai_title": copy["xianyu_title"],
            "ai_description": "\n\n".join(
                part
                for part in [copy["description"], copy["after_sale"], copy["shipping_note"]]
                if part
            ),
        }
    return generate_mock_copy(product)


def generate_mock_copy(product: dict[str, Any]) -> dict[str, str]:
    name = clean(product.get("name"))
    ip_name = clean(product.get("ip_name")) or "二次元周边"
    character_name = clean(product.get("character_name")) or "可自选角色"
    event_name = clean(product.get("event_name")) or "同系列活动"
    name_variants = clean(product.get("name_variants"))
    product_type = clean(product.get("product_type"))
    category = clean(product.get("category"))
    remark = clean(product.get("remark"))
    name_list = "、".join(line.strip() for line in name_variants.splitlines() if line.strip())
    stock = int(product.get("stock") or 0)
    sale_mode = "现货直拍" if stock > 0 else "预售可拍"

    title_parts = [sale_mode, ip_name, character_name, event_name, product_type, name, "代购"]
    title = " ".join(part for part in title_parts if part).strip()[:60]
    description_lines = [
        f"【{sale_mode}】{name}",
        f"IP：{ip_name}",
        f"角色：{character_name}",
        f"活动：{event_name}",
    ]
    if product_type:
        description_lines.append(f"货品类型：{product_type}")
    if category:
        description_lines.append(f"分类：{category}")
    description_lines.extend(
        [
            f"可选名称/角色：{name_list or character_name or name}",
            f"库存：{stock} 件" if stock > 0 else "库存：预售/补款批次以实际到货为准",
        ]
    )
    if remark:
        description_lines.append(f"备注：{remark}")
    description_lines.extend(
        [
            "",
            "支持现货直拍，预售商品请先确认批次、到货时间和角色。",
            "官瑕默认不退不换，完美主义请谨慎拍。",
            "默认包邮，偏远地区或特殊快递需求请先沟通。",
            "可自选角色的商品请下单备注，未备注默认随机或按库存发。",
        ]
    )
    return {"ai_title": title, "ai_description": "\n".join(description_lines).strip()}


def clean(value: Any) -> str:
    return str(value or "").strip()
