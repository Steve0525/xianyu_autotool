from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image


SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


@dataclass(frozen=True)
class CropBox:
    x: int
    y: int
    width: int
    height: int
    area: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    def to_dict(self) -> dict[str, int]:
        return asdict(self)


@dataclass(frozen=True)
class CropResult:
    source_path: str
    output_path: str
    box: CropBox

    def to_dict(self) -> dict[str, object]:
        return {
            "source_path": self.source_path,
            "output_path": self.output_path,
            "box": self.box.to_dict(),
        }


def iter_image_paths(input_path: Path) -> list[Path]:
    if input_path.is_file():
        return [input_path]
    return sorted(
        path
        for path in input_path.rglob("*")
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS
    )


def detect_product_boxes(
    image_path: Path,
    min_area_ratio: float = 0.008,
    padding: int = 18,
    merge_gap: int = 18,
) -> list[CropBox]:
    image = _read_bgr(image_path)
    height, width = image.shape[:2]

    mask = _foreground_mask(image)
    kernel_size = max(5, min(width, height) // 120)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel_size, kernel_size))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel, iterations=1)

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    min_area = int(width * height * min_area_ratio)
    boxes: list[CropBox] = []
    for contour in contours:
        x, y, box_width, box_height = cv2.boundingRect(contour)
        area = box_width * box_height
        if area < min_area:
            continue
        if box_width < 24 or box_height < 24:
            continue
        boxes.append(_pad_box(x, y, box_width, box_height, width, height, padding))

    return _sort_boxes(_merge_nearby_boxes(boxes, width, height, merge_gap))


def crop_image(
    image_path: Path,
    output_dir: Path,
    min_area_ratio: float = 0.008,
    padding: int = 18,
    merge_gap: int = 18,
) -> list[CropResult]:
    output_dir.mkdir(parents=True, exist_ok=True)
    boxes = detect_product_boxes(image_path, min_area_ratio, padding, merge_gap)
    image = Image.open(image_path).convert("RGBA")
    results: list[CropResult] = []

    for index, box in enumerate(boxes, start=1):
        crop = image.crop((box.x, box.y, box.right, box.bottom))
        output_path = output_dir / f"{image_path.stem}__crop_{index:03d}.png"
        crop.save(output_path)
        results.append(
            CropResult(
                source_path=str(image_path),
                output_path=str(output_path),
                box=box,
            )
        )

    return results


def _read_bgr(image_path: Path) -> np.ndarray:
    raw = np.fromfile(str(image_path), dtype=np.uint8)
    image = cv2.imdecode(raw, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"Cannot read image: {image_path}")
    return image


def _foreground_mask(image: np.ndarray) -> np.ndarray:
    height, width = image.shape[:2]
    border = np.concatenate(
        [
            image[: max(1, height // 30), :, :].reshape(-1, 3),
            image[-max(1, height // 30) :, :, :].reshape(-1, 3),
            image[:, : max(1, width // 30), :].reshape(-1, 3),
            image[:, -max(1, width // 30) :, :].reshape(-1, 3),
        ],
        axis=0,
    )
    background = np.median(border, axis=0).astype(np.uint8)
    background_image = np.full_like(image, background.reshape(1, 1, 3))
    diff = cv2.absdiff(image, background_image)
    distance = cv2.cvtColor(diff, cv2.COLOR_BGR2GRAY)
    _, mask = cv2.threshold(distance, 26, 255, cv2.THRESH_BINARY)

    saturation = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)[:, :, 1]
    sat_mask = cv2.threshold(saturation, 35, 255, cv2.THRESH_BINARY)[1]
    return cv2.bitwise_or(mask, sat_mask)


def _pad_box(
    x: int,
    y: int,
    width: int,
    height: int,
    image_width: int,
    image_height: int,
    padding: int,
) -> CropBox:
    left = max(0, x - padding)
    top = max(0, y - padding)
    right = min(image_width, x + width + padding)
    bottom = min(image_height, y + height + padding)
    return CropBox(left, top, right - left, bottom - top, (right - left) * (bottom - top))


def _merge_nearby_boxes(
    boxes: list[CropBox],
    image_width: int,
    image_height: int,
    merge_gap: int,
) -> list[CropBox]:
    merged = boxes[:]
    changed = True
    while changed:
        changed = False
        next_boxes: list[CropBox] = []
        used = [False] * len(merged)
        for i, first in enumerate(merged):
            if used[i]:
                continue
            current = first
            used[i] = True
            for j, second in enumerate(merged[i + 1 :], start=i + 1):
                if used[j]:
                    continue
                if _boxes_touch(current, second, merge_gap):
                    current = _union_box(current, second, image_width, image_height)
                    used[j] = True
                    changed = True
            next_boxes.append(current)
        merged = next_boxes
    return merged


def _boxes_touch(first: CropBox, second: CropBox, gap: int) -> bool:
    return not (
        first.right + gap < second.x
        or second.right + gap < first.x
        or first.bottom + gap < second.y
        or second.bottom + gap < first.y
    )


def _union_box(first: CropBox, second: CropBox, image_width: int, image_height: int) -> CropBox:
    left = max(0, min(first.x, second.x))
    top = max(0, min(first.y, second.y))
    right = min(image_width, max(first.right, second.right))
    bottom = min(image_height, max(first.bottom, second.bottom))
    return CropBox(left, top, right - left, bottom - top, (right - left) * (bottom - top))


def _sort_boxes(boxes: list[CropBox]) -> list[CropBox]:
    if not boxes:
        return []
    median_height = float(np.median([box.height for box in boxes]))
    row_size = max(1, int(median_height * 0.7))
    return sorted(boxes, key=lambda box: (box.y // row_size, box.x))
