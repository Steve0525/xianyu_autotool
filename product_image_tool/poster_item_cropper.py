from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image


STAND_CHARACTER_ORDER = ["鹿目圆", "晓美焰", "巴麻美", "美树沙耶香", "佐仓杏子"]
BADGE_CHARACTER_ORDER = ["鹿目圆", "晓美焰", "巴麻美", "美树沙耶香", "佐仓杏子", "丘比"]


@dataclass(frozen=True)
class PosterItemCrop:
    source_path: str
    output_path: str
    product_name: str
    product_type: str
    character_name: str
    box: dict[str, int]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def crop_poster_item(
    image_path: Path,
    output_dir: Path,
    product_name: str,
    padding_x: int = 12,
    padding_top: int = 28,
    padding_bottom: int = 34,
) -> PosterItemCrop:
    image = Image.open(image_path).convert("RGB")
    array = np.array(image)
    height, width = array.shape[:2]

    product_type = _infer_product_type(product_name)
    character_name = _infer_character_name(product_name, product_type)
    bands = _find_product_bands(array)
    if not bands:
        raise ValueError("No product bands found in poster image.")

    row_index = _select_band_index(product_type, bands, height)
    row = _expand_product_row(sorted(bands, key=lambda band: band[0])[row_index], product_type, height)
    row_left, row_top, row_right, row_bottom = _detect_band_bounds(array, row)

    character_order = STAND_CHARACTER_ORDER if product_type == "stand" else BADGE_CHARACTER_ORDER
    character_index = character_order.index(character_name)
    slot_width = (row_right - row_left) / len(character_order)

    left = int(row_left + slot_width * character_index) - padding_x
    right = int(row_left + slot_width * (character_index + 1)) + padding_x
    top = row_top + _row_header_offset(row_bottom - row_top, product_type) - padding_top
    bottom = _row_crop_bottom(row_top, row_bottom, product_type, padding_bottom)

    left = max(0, left)
    top = max(0, top)
    right = min(width, right)
    bottom = min(height, bottom)

    output_dir.mkdir(parents=True, exist_ok=True)
    safe_name = _safe_filename(product_name)
    output_path = output_dir / f"{image_path.stem}__{safe_name}.png"
    image.crop((left, top, right, bottom)).save(output_path)

    return PosterItemCrop(
        source_path=str(image_path),
        output_path=str(output_path),
        product_name=product_name,
        product_type=product_type,
        character_name=character_name,
        box={
            "x": left,
            "y": top,
            "width": right - left,
            "height": bottom - top,
        },
    )


def _find_product_bands(array: np.ndarray) -> list[tuple[int, int]]:
    mask = _pale_panel_mask(array)
    row_scores = mask.mean(axis=1)
    min_score = 0.48
    ranges: list[tuple[int, int]] = []
    in_range = False
    start = 0
    for y, score in enumerate(row_scores):
        if score >= min_score and not in_range:
            start = y
            in_range = True
        elif score < min_score and in_range:
            if y - start > 80:
                ranges.append((start, y))
            in_range = False
    if in_range and len(row_scores) - start > 80:
        ranges.append((start, len(row_scores)))
    return _merge_close_ranges(ranges, max_gap=80)


def _detect_band_bounds(array: np.ndarray, row: tuple[int, int]) -> tuple[int, int, int, int]:
    mask = _pale_panel_mask(array)
    row_top, row_bottom = row
    band_mask = mask[row_top:row_bottom, :]
    col_scores = band_mask.mean(axis=0)
    active = np.where(col_scores > 0.08)[0]
    if active.size == 0:
        return 0, row_top, array.shape[1], row_bottom
    groups = _contiguous_groups(active.tolist())
    left, right = max(groups, key=lambda group: group[1] - group[0])
    return int(left), row_top, int(right) + 1, row_bottom


def _pale_panel_mask(array: np.ndarray) -> np.ndarray:
    rgb = array.astype(np.int16)
    red = rgb[:, :, 0]
    green = rgb[:, :, 1]
    blue = rgb[:, :, 2]
    is_light = (red > 218) & (green > 198) & (blue > 218)
    is_pink_or_lavender = ((red - green) > 5) | ((blue - green) > 5)
    not_white = ~((red > 246) & (green > 246) & (blue > 246))
    return is_light & is_pink_or_lavender & not_white


def _infer_product_type(product_name: str) -> str:
    if "立牌" in product_name:
        return "stand"
    if "徽章" in product_name:
        return "badge"
    raise ValueError(f"Cannot infer poster product type from name: {product_name}")


def _infer_character_name(product_name: str, product_type: str) -> str:
    character_order = STAND_CHARACTER_ORDER if product_type == "stand" else BADGE_CHARACTER_ORDER
    for character_name in character_order:
        if character_name in product_name:
            return character_name
    raise ValueError(f"Cannot infer character name from product name: {product_name}")


def _select_band_index(product_type: str, bands: list[tuple[int, int]], image_height: int) -> int:
    sorted_bands = sorted(bands, key=lambda band: band[0])
    if product_type == "badge":
        badge_candidates = [
            index
            for index, band in enumerate(sorted_bands)
            if image_height * 0.20 < band[0] < image_height * 0.55
        ]
        return badge_candidates[0] if badge_candidates else 0
    if len(sorted_bands) < 2:
        return len(sorted_bands) - 1
    lower_bands = [index for index, band in enumerate(sorted_bands) if band[0] > image_height * 0.45]
    return lower_bands[0] if lower_bands else 1


def _merge_close_ranges(ranges: list[tuple[int, int]], max_gap: int) -> list[tuple[int, int]]:
    if not ranges:
        return []
    merged = [ranges[0]]
    for start, end in ranges[1:]:
        prev_start, prev_end = merged[-1]
        if start - prev_end <= max_gap:
            merged[-1] = (prev_start, end)
        else:
            merged.append((start, end))
    return merged


def _expand_product_row(row: tuple[int, int], product_type: str, image_height: int) -> tuple[int, int]:
    row_top, row_bottom = row
    if product_type == "stand":
        return row_top, min(image_height, max(row_bottom, row_top + int(image_height * 0.33)))
    if product_type == "badge":
        return row_top, min(image_height, max(row_bottom, row_top + int(image_height * 0.24)))
    return row


def _row_header_offset(row_height: int, product_type: str) -> int:
    if product_type == "stand":
        return max(100, int(row_height * 0.18))
    return max(30, int(row_height * 0.12))


def _row_crop_bottom(row_top: int, row_bottom: int, product_type: str, padding_bottom: int) -> int:
    if product_type == "stand":
        return row_bottom - max(20, int((row_bottom - row_top) * 0.04))
    return row_bottom + padding_bottom


def _contiguous_groups(values: list[int]) -> list[tuple[int, int]]:
    if not values:
        return []
    groups: list[tuple[int, int]] = []
    start = values[0]
    previous = values[0]
    for value in values[1:]:
        if value == previous + 1:
            previous = value
            continue
        groups.append((start, previous))
        start = value
        previous = value
    groups.append((start, previous))
    return groups


def _safe_filename(value: str) -> str:
    cleaned = "".join(char if char.isalnum() or char in "-_." else "_" for char in value)
    return cleaned[:96].strip("_") or "poster_item"
