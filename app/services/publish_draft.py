from __future__ import annotations

from pathlib import Path
from typing import Any

from PIL import Image


DEFAULT_CATEGORY = "其他闲置"
DEFAULT_SHIPPING_MODE = "包邮"
MAX_DESCRIPTION_LENGTH = 1500
MAX_PUBLISH_IMAGES = 9


def build_publish_draft(
    product: dict[str, Any],
    skus: list[dict[str, Any]] | None = None,
    spec_groups: list[dict[str, Any]] | None = None,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    base_dir = base_dir or Path(__file__).resolve().parent.parent.parent
    skus = skus if skus is not None else product.get("skus") or []
    spec_groups = spec_groups if spec_groups is not None else product.get("spec_groups") or []

    images = build_images(product, base_dir)
    description = build_publish_description(product)
    normalized_spec_groups = build_spec_groups(spec_groups, skus)
    sku_items = build_sku_items(product, skus, normalized_spec_groups, base_dir)
    saved_settings = product.get("publish_settings") or {}
    draft = {
        "product_id": product.get("id"),
        "images": images,
        "description": description,
        "description_length": len(description),
        "category": saved_settings.get("category") or product.get("category") or DEFAULT_CATEGORY,
        "spec_groups": normalized_spec_groups,
        "sku_items": sku_items,
        "is_multi_sku": len(sku_items) > 1,
        "shipping_settings": {
            "mode": saved_settings.get("shipping_mode") or DEFAULT_SHIPPING_MODE,
            "location": saved_settings.get("location") or "默认所在地",
            "service_options": saved_settings.get("service_options") or [],
            "pickup": bool(saved_settings.get("pickup")),
        },
        "source_settings": saved_settings,
    }
    issues = validate_publish_draft(draft)
    draft["errors"] = issues["errors"]
    draft["warnings"] = issues["warnings"]
    draft["can_publish"] = not draft["errors"]
    return draft


def build_images(product: dict[str, Any], base_dir: Path) -> list[dict[str, Any]]:
    images = []
    publish_paths = [
        path
        for path in (product.get("image_paths") or [])
        if not is_local_cover_only_image(str(path or ""))
    ]
    for index, path in enumerate(publish_paths):
        path_text = str(path or "").strip()
        if not path_text:
            continue
        resolved = base_dir / path_text.lstrip("/")
        exists = resolved.exists()
        width = height = size_bytes = 0
        if exists:
            size_bytes = resolved.stat().st_size
            try:
                with Image.open(resolved) as opened:
                    width, height = opened.size
            except Exception:
                pass
        images.append(
            {
                "path": path_text,
                "is_primary": index == 0,
                "exists": exists,
                "width": width,
                "height": height,
                "bytes": size_bytes,
                "low_resolution": bool(
                    exists
                    and (
                        (width and height and max(width, height) < 500)
                        or (not width and size_bytes < 20_000)
                    )
                ),
            }
        )
    return images


def build_publish_description(product: dict[str, Any]) -> str:
    title = str(
        product.get("manual_title")
        or product.get("xianyu_title")
        or product.get("name")
        or ""
    ).strip()
    body = str(
        product.get("manual_description")
        or product.get("description")
        or product.get("name")
        or ""
    ).strip()
    return body or title


def build_spec_groups(
    spec_groups: list[dict[str, Any]],
    skus: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    groups = []
    for group in spec_groups:
        name = str(group.get("spec_name") or group.get("name") or "").strip()
        values = []
        for value in group.get("values", []):
            value_name = str(value.get("value_name") or value.get("value") or "").strip()
            if value_name and value_name not in values:
                values.append(value_name)
        if name and values:
            groups.append({"name": name, "values": values})
    if groups:
        return groups

    sku_names = [
        str(sku.get("sku_name") or "").strip()
        for sku in skus
        if str(sku.get("sku_name") or "").strip()
    ]
    if len(sku_names) > 1:
        return [{"name": "商品类型", "values": sku_names}]
    return []


def build_sku_items(
    product: dict[str, Any],
    skus: list[dict[str, Any]],
    spec_groups: list[dict[str, Any]],
    base_dir: Path,
) -> list[dict[str, Any]]:
    sku_rows = [
        sku for sku in skus if str(sku.get("sku_name") or "").strip()
    ]
    if not sku_rows:
        return [
            {
                "name": "单规格",
                "spec_values": {},
                "price": float(product.get("price") or 0),
                "stock": int(product.get("stock") or 0),
                "image_path": first_product_image(product),
                "image_exists": image_exists(base_dir, first_product_image(product)),
            }
        ]

    items = []
    for sku in sku_rows:
        image_path = str(sku.get("image_path") or first_product_image(product) or "").strip()
        items.append(
            {
                "name": str(sku.get("sku_name") or "").strip(),
                "spec_values": normalize_sku_spec_values(sku, spec_groups),
                "price": float(sku.get("price") or 0),
                "stock": int(sku.get("stock") or 0),
                "image_path": image_path,
                "image_exists": image_exists(base_dir, image_path),
            }
        )
    return items


def normalize_sku_spec_values(
    sku: dict[str, Any],
    spec_groups: list[dict[str, Any]],
) -> dict[str, str]:
    values = sku.get("spec_values") or []
    if values:
        normalized = {}
        for item in values:
            name = str(item.get("name") or "").strip()
            value = str(item.get("value") or "").strip()
            if name and value:
                normalized[name] = value
        if normalized:
            return normalized

    sku_name = str(sku.get("sku_name") or "").strip()
    if spec_groups:
        return {spec_groups[0]["name"]: sku_name}
    return {"商品类型": sku_name} if sku_name else {}


def validate_publish_draft(draft: dict[str, Any]) -> dict[str, list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    if not draft["images"]:
        errors.append("缺少商品图片")
    if len(draft["images"]) > MAX_PUBLISH_IMAGES:
        errors.append(
            f"商品图片共 {len(draft['images'])} 张，发布前请删选到 {MAX_PUBLISH_IMAGES} 张以内"
        )
    missing_images = [image["path"] for image in draft["images"] if not image["exists"]]
    if missing_images:
        errors.append(f"图片文件不存在：{', '.join(missing_images[:3])}")
    low_resolution = [image for image in draft["images"] if image.get("low_resolution")]
    if low_resolution:
        examples = ", ".join(
            f"{image['width']}×{image['height']}" if image.get("width") else image["path"]
            for image in low_resolution[:3]
        )
        errors.append(f"检测到低清缩略图，禁止发布：{examples}")

    if not draft["description"].strip():
        errors.append("缺少宝贝描述")
    if draft["description_length"] > MAX_DESCRIPTION_LENGTH:
        errors.append(f"宝贝描述超过 {MAX_DESCRIPTION_LENGTH} 字")

    if not draft["category"]:
        errors.append("缺少商品分类")

    if draft["is_multi_sku"] and not draft["spec_groups"]:
        errors.append("多规格商品缺少规格组")

    for sku in draft["sku_items"]:
        if sku["price"] <= 0:
            errors.append(f"SKU「{sku['name']}」缺少价格")
        if sku["stock"] < 0:
            errors.append(f"SKU「{sku['name']}」库存不能小于 0")
        if not sku["spec_values"] and draft["is_multi_sku"]:
            errors.append(f"SKU「{sku['name']}」缺少规格值")
        if sku["image_path"] and not sku["image_exists"]:
            warnings.append(f"SKU「{sku['name']}」图片不存在，将使用商品主图或空图")

    if draft["shipping_settings"]["location"] == "默认所在地":
        warnings.append("所在地当前使用闲鱼页面默认值")

    return {"errors": dedupe(errors), "warnings": dedupe(warnings)}


def first_product_image(product: dict[str, Any]) -> str:
    return next(
        (
            str(path or "").strip()
            for path in product.get("image_paths") or []
            if str(path or "").strip()
            and not is_local_cover_only_image(str(path or ""))
        ),
        "",
    )


def is_local_cover_only_image(path: str) -> bool:
    filename = Path(str(path or "")).name
    return filename.startswith("activity-batch-") and filename.endswith("-overview.jpg")


def image_exists(base_dir: Path, path: str) -> bool:
    if not path:
        return False
    return (base_dir / path.lstrip("/")).exists()


def dedupe(items: list[str]) -> list[str]:
    seen = set()
    result = []
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result
