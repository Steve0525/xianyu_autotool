from __future__ import annotations

import csv
import io
import re
import shutil
from pathlib import Path
from typing import Any


HEADER_ALIASES = {
    "name": {"name", "title", "商品名称", "标题", "名称", "货品名称"},
    "price": {"price", "价格", "售价", "销售价", "闲鱼价格"},
    "stock": {"stock", "库存", "数量", "剩余库存"},
    "description": {"description", "desc", "描述", "商品描述", "详情"},
    "image_paths": {"image_paths", "images", "图片", "图片路径", "image", "image_path", "货品图片"},
    "ip_name": {"ip_name", "IP", "ip", "所属IP", "所属 IP"},
    "character_name": {"character_name", "角色"},
    "event_name": {"event_name", "活动", "活动名称", "快闪店名称", "活动/快闪店名称"},
    "cost_price": {"cost_price", "成本", "成本单价", "成本单价（元）", "成本单价(元)"},
    "product_type": {"product_type", "货品类型", "类型"},
    "category": {"category", "分类"},
    "remark": {"remark", "备注"},
}


def parse_product_text(raw_text: str) -> list[dict[str, Any]]:
    text = raw_text.strip()
    if not text:
        return []

    rows = parse_table_text(text)
    if rows:
        return rows

    return parse_block_text(text)



def parse_sku_price_text(raw_text: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in raw_text.replace("\r\n", "\n").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        parts = split_sku_price_line(stripped)
        if not parts:
            continue
        name, price = parts
        if name:
            rows.append({"name": name, "price": price})
    return rows


def split_sku_price_line(line: str) -> tuple[str, float] | None:
    for separator in ("\t", ",", "，", "|"):
        if separator not in line:
            continue
        left, right = line.rsplit(separator, 1)
        price = parse_float(right, default=-1)
        if left.strip() and price >= 0:
            return left.strip(), price

    match = re.match(r"^(?P<name>.+?)\s+(?:¥|￥)?(?P<price>\d+(?:\.\d+)?)\s*$", line)
    if not match:
        return None
    return match.group("name").strip(), parse_float(match.group("price"), default=0)


def parse_table_text(text: str) -> list[dict[str, Any]]:
    first_line = text.splitlines()[0]
    delimiter = "\t" if "\t" in first_line else ","
    if delimiter == "," and "," not in first_line:
        return []

    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames:
        return []

    rows = [normalize_row(row) for row in reader]
    return [row for row in rows if row["name"]]


def parse_block_text(text: str) -> list[dict[str, Any]]:
    products: list[dict[str, Any]] = []
    blocks = [block.strip() for block in text.replace("\r\n", "\n").split("\n\n") if block.strip()]

    for block in blocks:
        row: dict[str, str] = {}
        description_lines: list[str] = []
        current_key: str | None = None

        for line in block.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            key, value = split_key_value(stripped)
            normalized_key = canonical_key(key) if key else None
            if normalized_key:
                current_key = normalized_key
                if normalized_key == "description":
                    description_lines = [value]
                else:
                    row[normalized_key] = value
                continue

            if current_key == "description":
                description_lines.append(stripped)

        if description_lines:
            row["description"] = "\n".join(description_lines).strip()

        product = normalize_row(row)
        if product["name"]:
            products.append(product)

    return products


def split_key_value(line: str) -> tuple[str | None, str]:
    for separator in ("：", ":"):
        if separator in line:
            key, value = line.split(separator, 1)
            key = key.strip()
            if canonical_key(key):
                return key, value.strip()
    return None, line


def canonical_key(key: str) -> str | None:
    key = key.strip()
    for target, aliases in HEADER_ALIASES.items():
        if key in aliases:
            return target
    return None


def normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    normalized: dict[str, Any] = {}
    for target, aliases in HEADER_ALIASES.items():
        for key, value in row.items():
            clean_key = normalize_header(key)
            if clean_key in aliases or clean_key == target:
                normalized[target] = value
                break

    normalized["name"] = str(normalized.get("name") or "").strip()
    normalized["cost_price"] = parse_float(normalized.get("cost_price"), default=0)
    normalized["price"] = parse_float(normalized.get("price"), default=normalized["cost_price"])
    normalized["stock"] = int(parse_float(normalized.get("stock"), default=1))
    normalized["description"] = str(normalized.get("description") or "").strip()
    normalized["image_paths"] = str(normalized.get("image_paths") or "").strip()
    normalized["ip_name"] = str(normalized.get("ip_name") or "").strip()
    normalized["character_name"] = str(normalized.get("character_name") or "").strip()
    normalized["event_name"] = str(normalized.get("event_name") or "").strip()
    normalized["product_type"] = str(normalized.get("product_type") or "").strip()
    normalized["category"] = str(normalized.get("category") or "").strip()
    normalized["remark"] = str(normalized.get("remark") or "").strip()
    if not normalized["description"]:
        normalized["description"] = build_import_description(normalized)
    return normalized


def normalize_header(key: Any) -> str:
    return str(key or "").replace("\ufeff", "").strip()


def build_import_description(row: dict[str, Any]) -> str:
    lines = []
    for label, key in (
        ("活动", "event_name"),
        ("角色", "character_name"),
        ("IP", "ip_name"),
        ("货品类型", "product_type"),
        ("分类", "category"),
        ("备注", "remark"),
    ):
        value = str(row.get(key) or "").strip()
        if value:
            lines.append(f"{label}：{value}")
    return "\n".join(lines)


def parse_float(value: Any, default: float) -> float:
    if value is None or value == "":
        return default
    try:
        return float(
            str(value)
            .replace("¥", "")
            .replace("￥", "")
            .replace(",", "")
            .strip()
        )
    except ValueError:
        return default


def copy_import_images(raw_paths: str, upload_dir: Path) -> list[str]:
    image_paths: list[str] = []
    if not raw_paths:
        return image_paths

    upload_dir.mkdir(parents=True, exist_ok=True)
    for item in raw_paths.split(";"):
        source = Path(item.strip().strip('"'))
        if not source.exists() or not source.is_file():
            continue
        target = upload_dir / f"imported_{source.name}"
        counter = 1
        while target.exists():
            target = upload_dir / f"imported_{counter}_{source.name}"
            counter += 1
        shutil.copy2(source, target)
        image_paths.append(f"/uploads/{target.name}")
    return image_paths
