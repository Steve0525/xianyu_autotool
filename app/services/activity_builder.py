from __future__ import annotations

import base64
import json
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


DEFAULT_ACTIVITY_MODEL = "gpt-5.6"
CHATGPT_IMAGE_LIMIT = 20


@dataclass(frozen=True)
class PricingRule:
    markup_rate: float = 0.0
    fixed_fee: float = 10.0
    shipping_fee: float = 0.0
    round_to: float = 1.0


def suggest_price(original_price: float, rule: PricingRule, component_count: int = 1) -> float:
    original = max(float(original_price or 0), 0)
    components = max(int(component_count or 1), 1)
    raw = (
        original * (1 + max(rule.markup_rate, 0))
        + max(rule.fixed_fee, 0) * components
        + max(rule.shipping_fee, 0)
    )
    unit = max(float(rule.round_to or 0), 0.01)
    return round(math.ceil((raw - 1e-9) / unit) * unit, 2)


def chatgpt_image_filename(image: dict[str, Any]) -> str:
    image_id = int(image["id"])
    kind = str(image.get("image_kind") or "gallery")
    original = Path(str(image.get("original_filename") or image.get("image_path") or "image.jpg")).name
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", original) or "image.jpg"
    return f"I{image_id}_{kind}_{safe}"


def build_chatgpt_activity_prompt(
    images: list[dict[str, Any]],
    event_name: str,
    ip_name: str = "",
    notes: str = "",
    group_mode: str = "merged",
) -> str:
    manifest = "\n".join(
        f"- 图片 I{int(image['id'])}："
        f"{_image_kind_label(image.get('image_kind'))}；"
        f"文件名 {chatgpt_image_filename(image)}"
        for image in images
    )
    return f"""
请分析我随本消息上传的全部商品图片，并严格按下面规则输出闲鱼商品草稿。

{_build_prompt(event_name=event_name, ip_name=ip_name, notes=notes, group_mode=group_mode)}

图片清单：
{manifest or "- 暂无图片"}

请只返回一个 JSON 对象，不要使用 Markdown 代码块，不要补充解释。格式必须是：
{{
  "sku_pool": [
    {{
      "sku_key": "sku_001",
      "series_name": "同一闲鱼链接使用的系列名称",
      "item_name": "买家看到的 SKU 名称",
      "character_name": "角色名，没有则留空",
      "product_type": "商品类型",
      "spec_name": "商品类型",
      "original_price": 22,
      "stock": 1,
      "component_count": 1,
      "source_image_ids": [1, 5],
      "sku_image_ids": [9],
      "evidence": "实拍图与价目图的对应依据",
      "confidence": 0.9,
      "needs_review": false
    }}
  ],
  "groups": [
    {{
      "group_key": "all",
      "group_name": "全部商品",
      "sku_keys": ["sku_001"]
    }}
  ]
}}

source_image_ids 只填写图片编号 I 后面的数字。库存没有明确证据时填 1，并把 needs_review 设为 true。
组合 SKU 的 original_price 填组件原价之和，component_count 填独立商品件数。
""".strip()


def build_chatgpt_activity_batches(
    images: list[dict[str, Any]],
    event_name: str,
    ip_name: str = "",
    notes: str = "",
    image_limit: int = CHATGPT_IMAGE_LIMIT,
    group_mode: str = "merged",
) -> list[dict[str, Any]]:
    """Build prompts for sending at most ``image_limit`` images per ChatGPT message."""
    limit = max(int(image_limit or CHATGPT_IMAGE_LIMIT), 1)
    chunks = [images[index : index + limit] for index in range(0, len(images), limit)]
    if not chunks:
        return []
    if len(chunks) == 1:
        return [
            {
                "number": 1,
                "total": 1,
                "images": chunks[0],
                "image_ids": [int(image["id"]) for image in chunks[0]],
                "prompt": build_chatgpt_activity_prompt(
                    chunks[0], event_name=event_name, ip_name=ip_name, notes=notes, group_mode=group_mode
                ),
            }
        ]

    all_manifest = "\n".join(
        f"- 图片 I{int(image['id'])}："
        f"{_image_kind_label(image.get('image_kind'))}；"
        f"文件名 {chatgpt_image_filename(image)}"
        for image in images
    )
    batches: list[dict[str, Any]] = []
    total = len(chunks)
    for number, chunk in enumerate(chunks, start=1):
        current_manifest = "\n".join(
            f"- 图片 I{int(image['id'])}："
            f"{_image_kind_label(image.get('image_kind'))}；"
            f"文件名 {chatgpt_image_filename(image)}"
            for image in chunk
        )
        if number < total:
            prompt = f"""
这是同一个活动识图任务的第 {number}/{total} 批。我本次上传了 {len(chunk)} 张图片。
请分析并记住本批图片，后续批次会继续在当前对话发送。现在不要输出商品 JSON，完成后只回复“已记录第 {number} 批”。

{_build_prompt(event_name=event_name, ip_name=ip_name, notes=notes, group_mode=group_mode)}

本批图片清单：
{current_manifest}

图片编号以文件名开头的 I 加数字为准；后续最终结果中的 source_image_ids 必须使用这些编号。
""".strip()
        else:
            prompt = build_chatgpt_activity_prompt(
                images, event_name=event_name, ip_name=ip_name, notes=notes, group_mode=group_mode
            ).replace(
                "请分析我随本消息上传的全部商品图片，并严格按下面规则输出闲鱼商品草稿。",
                f"这是同一个活动识图任务的最后一批（第 {number}/{total} 批）。"
                "请结合当前对话前面各批已经分析的图片和本次上传的图片，"
                "严格按下面规则输出整个活动的闲鱼商品草稿。不要遗漏前面批次。",
                1,
            ).replace(
                "图片清单：\n" + all_manifest,
                "全部批次图片清单：\n" + all_manifest,
                1,
            )
        batches.append(
            {
                "number": number,
                "total": total,
                "images": chunk,
                "image_ids": [int(image["id"]) for image in chunk],
                "prompt": prompt,
            }
        )
    return batches


def parse_chatgpt_activity_result(
    raw_text: str,
    valid_image_ids: set[int] | None = None,
) -> list[dict[str, Any]]:
    return parse_chatgpt_activity_payload(raw_text, valid_image_ids)["items"]


def parse_chatgpt_activity_payload(
    raw_text: str,
    valid_image_ids: set[int] | None = None,
) -> dict[str, Any]:
    text = str(raw_text or "").strip()
    if not text:
        raise ValueError("请粘贴 ChatGPT 返回的 JSON")
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.IGNORECASE | re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        object_start, object_end = text.find("{"), text.rfind("}")
        array_start, array_end = text.find("["), text.rfind("]")
        if object_start >= 0 and object_end > object_start:
            payload = json.loads(text[object_start : object_end + 1])
        elif array_start >= 0 and array_end > array_start:
            payload = json.loads(text[array_start : array_end + 1])
        else:
            raise ValueError("无法解析 ChatGPT 结果，请确认复制了完整 JSON")
    raw_items = (
        payload.get("sku_pool", payload.get("items"))
        if isinstance(payload, dict)
        else payload
    )
    if not isinstance(raw_items, list):
        raise ValueError("ChatGPT 结果缺少 sku_pool 数组")
    group_by_sku: dict[str, str] = {}
    groups = payload.get("groups") if isinstance(payload, dict) else []
    if isinstance(groups, list):
        for group in groups:
            if not isinstance(group, dict):
                continue
            group_name = str(group.get("group_name") or "全部商品").strip() or "全部商品"
            for sku_key in group.get("sku_keys") or []:
                group_by_sku[str(sku_key)] = group_name
    for index, raw_item in enumerate(raw_items, start=1):
        if not isinstance(raw_item, dict):
            continue
        sku_key = str(raw_item.get("sku_key") or f"sku_{index:03d}")
        raw_item["sku_key"] = sku_key
        raw_item["group_name"] = group_by_sku.get(
            sku_key,
            str(raw_item.get("group_name") or "全部商品").strip() or "全部商品",
        )
    items = normalize_extracted_items(raw_items, valid_image_ids)
    if not items:
        raise ValueError("ChatGPT 结果中没有可用的商品条目")
    return {"items": items, "groups": groups if isinstance(groups, list) else []}


def complete_activity_item_name(
    item_name: str,
    character_name: str,
    product_type: str,
    component_count: int = 1,
) -> str:
    name = str(item_name or "").strip()
    character = str(character_name or "").strip()
    product = str(product_type or "").strip()
    if not name or not product or product.casefold() in name.casefold():
        return name
    if max(int(component_count or 1), 1) > 1 or any(
        marker in name for marker in ("+", "＋", "套装", "组合")
    ):
        return name
    base = name[:-1].strip() if name.endswith("款") else name
    if character and (base == character or name in {character, f"{character}款"}):
        return f"{character}{product}"
    if base in {"普通", "默认", "单", "角色", "款式"}:
        return product
    return f"{base}{product}"


def normalize_activity_item_name(
    series_name: str,
    item_name: str,
    character_name: str,
    product_type: str,
    component_count: int = 1,
) -> str:
    name = complete_activity_item_name(
        item_name,
        character_name,
        product_type,
        component_count,
    )
    series = str(series_name or "").strip()
    character = str(character_name or "").strip()
    product = str(product_type or "").strip()
    blind_kind = _blind_sale_kind(" ".join([name, product, series]))
    if not blind_kind:
        return _dedupe_repeated_suffix(name, product)

    if character and character in series:
        base = series[series.index(character) :].strip()
        if base and blind_kind not in base:
            return f"{base}{blind_kind}"
        return base or name

    cleaned = _dedupe_repeated_suffix(name, product)
    if blind_kind and blind_kind not in cleaned:
        cleaned = f"{cleaned}{blind_kind}"
    return cleaned


def _blind_sale_kind(text: str) -> str:
    if any(keyword in text for keyword in ("端盒", "整盒", "一盒", "盒装")):
        return "端盒"
    if any(keyword in text for keyword in ("盲盒", "盲抽", "一抽", "随机", "抽赏")):
        return "盲抽"
    return ""


def _dedupe_repeated_suffix(name: str, product_type: str) -> str:
    cleaned = str(name or "").strip()
    product = str(product_type or "").strip()
    if not cleaned or not product:
        return cleaned
    while cleaned.count(product) > 1:
        index = cleaned.rfind(product)
        cleaned = (cleaned[:index] + cleaned[index + len(product) :]).strip()
    return cleaned


def pricing_explanation(
    original_price: float,
    rule: PricingRule,
    suggested_price: float,
    component_count: int = 1,
) -> str:
    components = max(int(component_count or 1), 1)
    fee_text = (
        f"服务费 ¥{rule.fixed_fee:g}"
        if components == 1
        else f"服务费 ¥{rule.fixed_fee:g} × {components} 件"
    )
    return (
        f"原价 ¥{original_price:g} × (1 + {rule.markup_rate:.0%})"
        f" + {fee_text} + 运费 ¥{rule.shipping_fee:g}"
        f"，按 ¥{rule.round_to:g} 向上取整 = ¥{suggested_price:g}"
    )


def analyze_activity_images(
    images: list[dict[str, Any]],
    event_name: str,
    ip_name: str = "",
    notes: str = "",
    model: str | None = None,
    group_mode: str = "merged",
) -> list[dict[str, Any]]:
    if not images:
        raise ValueError("请先上传活动图片")
    if not os.environ.get("OPENAI_API_KEY"):
        raise RuntimeError("未配置 OPENAI_API_KEY，暂时无法自动识图；你仍可手工新增商品草稿")

    from openai import OpenAI

    product_images = [image for image in images if image.get("image_kind") == "product"]
    reference_images = [image for image in images if image.get("image_kind") != "product"]
    if not product_images:
        raise ValueError("请至少上传 1 张商品实拍图")
    image_chunks = [
        [*product_images, *reference_images][index : index + 20]
        for index in range(0, len(product_images) + len(reference_images), 20)
    ]
    client = OpenAI(api_key=os.environ["OPENAI_API_KEY"])
    model_name = model or os.environ.get("OPENAI_ACTIVITY_MODEL") or DEFAULT_ACTIVITY_MODEL
    all_raw_items: list[dict[str, Any]] = []
    for chunk_images in image_chunks:
        all_raw_items.extend(
            _analyze_image_chunk(
                client,
                model_name,
                chunk_images,
                event_name=event_name,
                ip_name=ip_name,
                notes=notes,
                group_mode=group_mode,
            )
        )
    valid_image_ids = {int(image["id"]) for image in images}
    return normalize_extracted_items(all_raw_items, valid_image_ids)


def _analyze_image_chunk(
    client: Any,
    model: str,
    images: list[dict[str, Any]],
    *,
    event_name: str,
    ip_name: str,
    notes: str,
    group_mode: str = "merged",
) -> list[dict[str, Any]]:
    content: list[dict[str, Any]] = [
        {
            "type": "input_text",
            "text": _build_prompt(
                event_name=event_name,
                ip_name=ip_name,
                notes=notes,
                group_mode=group_mode,
            ),
        }
    ]
    for image in images:
        image_id = int(image["id"])
        kind = str(image.get("image_kind") or "product")
        content.append(
            {
                "type": "input_text",
                "text": f"下面是图片 #{image_id}，类型：{'商品实拍' if kind == 'product' else '活动资料/价目说明'}。",
            }
        )
        content.append(
            {
                "type": "input_image",
                "image_url": _image_data_url(Path(image["absolute_path"])),
                "detail": "high",
            }
        )

    response = client.responses.create(
        model=model,
        input=[{"role": "user", "content": content}],
        text={
            "format": {
                "type": "json_schema",
                "name": "activity_merchandise",
                "strict": True,
                "schema": _activity_schema(),
            }
        },
    )
    payload = _extract_json(response)
    return payload.get("sku_pool") or payload.get("items") or []


def normalize_extracted_items(
    raw_items: list[dict[str, Any]],
    valid_image_ids: set[int] | None = None,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    by_base: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for raw in raw_items:
        series_name = str(raw.get("series_name") or "").strip()
        character_name = str(raw.get("character_name") or "").strip()
        product_type = str(raw.get("product_type") or "").strip()
        component_count = max(int(raw.get("component_count") or 1), 1)
        raw_item_name = str(raw.get("item_name") or "").strip()
        item_name = normalize_activity_item_name(
            series_name,
            raw_item_name,
            character_name,
            product_type,
            component_count,
        )
        if not series_name or not item_name:
            continue
        base_name = raw_item_name[:-1].strip() if raw_item_name.endswith("款") else raw_item_name
        base_key = (series_name.casefold(), base_name.casefold())
        candidates = by_base.get(base_key, [])
        existing = next(
            (
                candidate
                for candidate in candidates
                if product_type
                and str(candidate.get("product_type") or "").casefold() == product_type.casefold()
            ),
            None,
        )
        if existing is None and len(candidates) == 1:
            only = candidates[0]
            if not product_type or not str(only.get("product_type") or "").strip():
                existing = only
        source_ids = []
        for value in raw.get("source_image_ids") or []:
            image_id = _coerce_image_id(value)
            if image_id is None:
                continue
            if valid_image_ids is None or image_id in valid_image_ids:
                source_ids.append(image_id)
        sku_image_ids = []
        for value in raw.get("sku_image_ids") or []:
            image_id = _coerce_image_id(value)
            if image_id is None:
                continue
            if valid_image_ids is None or image_id in valid_image_ids:
                sku_image_ids.append(image_id)
        original_price = max(float(raw.get("original_price") or 0), 0)
        confidence = min(max(float(raw.get("confidence") or 0), 0), 1)
        if existing is not None:
            merged_ids = [*existing["source_image_ids"], *source_ids]
            existing["source_image_ids"] = list(dict.fromkeys(merged_ids))
            existing["sku_image_ids"] = list(
                dict.fromkeys([*existing.get("sku_image_ids", []), *sku_image_ids])
            )
            if existing["original_price"] <= 0 and original_price > 0:
                existing["original_price"] = original_price
            if confidence > existing["confidence"]:
                for field in ("character_name", "product_type", "spec_name"):
                    value = str(raw.get(field) or "").strip()
                    if value:
                        existing[field] = value
                existing["item_name"] = item_name
                existing["confidence"] = confidence
            elif not existing.get("product_type") and product_type:
                existing["product_type"] = product_type
                existing["character_name"] = existing.get("character_name") or character_name
                existing["item_name"] = item_name
            existing["component_count"] = max(
                existing["component_count"],
                max(int(raw.get("component_count") or 1), 1),
            )
            evidence = str(raw.get("evidence") or "").strip()
            if evidence and evidence not in existing["evidence"]:
                existing["evidence"] = "；".join(filter(None, [existing["evidence"], evidence]))
            existing["needs_review"] = (
                existing["needs_review"]
                or bool(raw.get("needs_review"))
                or existing["confidence"] < 0.75
                or existing["original_price"] <= 0
            )
            continue
        item = {
                "series_name": series_name,
                "item_name": item_name,
                "character_name": character_name,
                "product_type": product_type,
                "spec_name": "商品类型",
                "original_price": original_price,
                "stock": max(int(raw.get("stock") or 1), 0),
            "component_count": component_count,
            "group_name": str(raw.get("group_name") or "全部商品").strip() or "全部商品",
            "source_image_ids": list(dict.fromkeys(source_ids)),
            "sku_image_ids": list(dict.fromkeys(sku_image_ids)),
                "evidence": str(raw.get("evidence") or "").strip(),
                "confidence": confidence,
                "needs_review": bool(raw.get("needs_review")) or confidence < 0.75 or original_price <= 0,
        }
        result.append(item)
        by_base.setdefault(base_key, []).append(item)
    return result


def _coerce_image_id(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        match = re.search(r"\d+", str(value or ""))
        return int(match.group()) if match else None


def _image_kind_label(kind: Any) -> str:
    value = str(kind or "gallery")
    if value in {"product", "gallery"}:
        return "闲鱼发布主图"
    if value == "sku":
        return "单个 SKU 实拍图"
    return "活动资料/价目说明"


def _build_prompt(event_name: str, ip_name: str, notes: str, group_mode: str = "merged") -> str:
    grouping_instruction = (
        "groups 默认只输出一个 group_key=all、group_name=全部商品，并把 sku_pool 中所有 sku_key 全部放入该组。"
        if group_mode != "by_category"
        else "groups 按明确商品品类拆分；每个 SKU 必须且只能进入一个组，不得遗漏。"
    )
    return f"""
你是二次元活动周边的建品助理。请先建立完整 SKU 总资料池，再给出商品链接分组。

已知活动：{event_name or "未知"}
已知 IP：{ip_name or "未知"}
补充说明：{notes or "无"}

要求：
1. sku_pool 必须先覆盖资料图中全部可售 SKU，不遗漏、不重复；分组不能改变或删减总池。
2. 闲鱼发布主图只用于最终商品图册；活动资料/价目图用于读取商品和价格；单个 SKU 实拍图只绑定到对应 SKU 的 sku_image_ids。
3. {grouping_instruction}
4. series_name 是商品所属系列资料，不再决定最终拆成几个链接。
5. item_name 是闲鱼链接下面的规格值，不是完整商品标题。不要把 series_name 原样重复到 item_name，也不要把 product_type 重复拼接多次。
   如果同一个链接只有一个销售规格，item_name 写“商品类型”或“单款”即可；如果是角色/图案款，写“角色/图案 + 必要区分词”。
   盲盒类要把销售方式写清楚：盲抽写“角色/图案/主题 + 商品类型 + 盲抽”，端盒写“角色/图案/主题 + 商品类型 + 端盒”。同一个 item_name 中“盲抽/端盒/商品类型”只能出现一次。
   例如 series_name 为“2026轻音少女田井中律场面写冰箱贴”时，盲抽 SKU 的 item_name 应写“田井中律场面写冰箱贴盲抽”，不要写“田井中律冰箱贴盲抽亚克力冰箱贴盲抽”。
   product_type 单独填写商品类型，例如“冰箱贴”“亚克力冰箱贴”“场面写冰箱贴”；spec_name 统一填写“商品类型”。
6. original_price 只填写图片中明确出现或能明确对应的人民币价格。无法确认时填 0，禁止猜价。
7. stock 只有图片明确提供数量时才填写，否则填 1。
8. source_image_ids 是识别证据；sku_image_ids 只能填写“单个 SKU 实拍图”的编号，不能放发布主图或资料图。
9. evidence 简短说明依据；不确定、图文对应不清或缺价格时 needs_review=true。
10. 满赠商品也要进入 sku_pool，不要把宣传标题、日期或场贩说明误识别成商品。
11. 盲抽与端盒是两个销售 SKU；不要凭角色图把盲抽错误展开成确定款。
12. component_count 表示该 SKU 包含几个独立商品。单品填 1；组合装填实际件数，original_price 填各组件官方原价之和。
13. 每个 sku_key 必须唯一；groups 引用的 sku_key 必须来自 sku_pool，并确保全部 SKU 恰好被引用一次。
14. 输入图片可能被分批分析；只根据本次看到的资料给出结果，不要补造未出现的款式。
""".strip()


def _activity_schema() -> dict[str, Any]:
    item_properties = {
        "sku_key": {"type": "string"},
        "series_name": {"type": "string"},
        "item_name": {"type": "string"},
        "character_name": {"type": "string"},
        "product_type": {"type": "string"},
        "spec_name": {"type": "string"},
        "original_price": {"type": "number", "minimum": 0},
        "stock": {"type": "integer", "minimum": 0},
        "component_count": {"type": "integer", "minimum": 1},
        "source_image_ids": {"type": "array", "items": {"type": "integer"}},
        "sku_image_ids": {"type": "array", "items": {"type": "integer"}},
        "evidence": {"type": "string"},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "needs_review": {"type": "boolean"},
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["sku_pool", "groups"],
        "properties": {
            "sku_pool": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": list(item_properties),
                    "properties": item_properties,
                },
            },
            "groups": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["group_key", "group_name", "sku_keys"],
                    "properties": {
                        "group_key": {"type": "string"},
                        "group_name": {"type": "string"},
                        "sku_keys": {"type": "array", "items": {"type": "string"}},
                    },
                },
            },
        },
    }


def _image_data_url(image_path: Path) -> str:
    suffix = image_path.suffix.lower()
    mime_type = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".gif": "image/gif",
    }.get(suffix, "image/jpeg")
    encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
    return f"data:{mime_type};base64,{encoded}"


def _extract_json(response: Any) -> dict[str, Any]:
    output_text = getattr(response, "output_text", None)
    if output_text:
        return json.loads(output_text)
    dumped = response.model_dump() if hasattr(response, "model_dump") else json.loads(response.model_dump_json())
    for item in dumped.get("output", []):
        for content in item.get("content", []):
            if content.get("text"):
                return json.loads(content["text"])
    raise ValueError("OpenAI 响应中没有可解析的结构化结果")
