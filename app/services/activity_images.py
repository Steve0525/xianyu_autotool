from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps


OVERVIEW_SIZE = 1600
OVERVIEW_GAP = 20


def build_activity_listing_images(
    batch_id: int,
    images: list[dict[str, Any]],
    upload_dir: Path,
    selected_image_ids: set[int] | None = None,
) -> list[str]:
    """Build the Xianyu image list from actual photos only.

    When several actual photos are present, the first image is a generated
    overview and every selected original follows it. Reference/price images are
    intentionally excluded. The user chooses the final nine images before publish.
    """
    actual = [image for image in images if image.get("image_kind") == "product"]
    selected = [
        image
        for image in actual
        if selected_image_ids and int(image["id"]) in selected_image_ids
    ]
    if not selected:
        selected = actual
    if not selected:
        return []
    if len(selected) == 1:
        return [str(selected[0]["image_path"])]

    upload_dir.mkdir(parents=True, exist_ok=True)
    overview_name = f"activity-batch-{batch_id}-overview.jpg"
    overview_path = upload_dir / overview_name
    _make_overview(selected, overview_path, upload_dir.parent)
    return [f"/uploads/{overview_name}", *[str(image["image_path"]) for image in selected]]


def _make_overview(images: list[dict[str, Any]], output_path: Path, base_dir: Path) -> None:
    count = len(images)
    columns = min(3, math.ceil(math.sqrt(count)))
    rows = math.ceil(count / columns)
    cell_width = (OVERVIEW_SIZE - OVERVIEW_GAP * (columns + 1)) // columns
    cell_height = (OVERVIEW_SIZE - OVERVIEW_GAP * (rows + 1)) // rows
    canvas = Image.new("RGB", (OVERVIEW_SIZE, OVERVIEW_SIZE), "#f4f4f4")

    for index, image in enumerate(images):
        source = _resolve_image_path(str(image["image_path"]), base_dir)
        with Image.open(source) as opened:
            normalized = ImageOps.exif_transpose(opened).convert("RGB")
            fitted = ImageOps.contain(normalized, (cell_width, cell_height))
            column = index % columns
            row = index // columns
            left = OVERVIEW_GAP + column * (cell_width + OVERVIEW_GAP)
            top = OVERVIEW_GAP + row * (cell_height + OVERVIEW_GAP)
            left += (cell_width - fitted.width) // 2
            top += (cell_height - fitted.height) // 2
            canvas.paste(fitted, (left, top))

    canvas.save(output_path, format="JPEG", quality=92, optimize=True)


def _resolve_image_path(image_path: str, base_dir: Path) -> Path:
    path = Path(image_path)
    if path.is_absolute():
        return path
    return base_dir / image_path.lstrip("/\\")
