from __future__ import annotations

from pathlib import Path
from typing import Any


def build_activity_listing_images(
    batch_id: int,
    images: list[dict[str, Any]],
    upload_dir: Path,
    selected_image_ids: set[int] | None = None,
) -> list[str]:
    """Return only explicitly uploaded gallery images for the Xianyu gallery."""
    actual = [
        image
        for image in images
        if image.get("image_kind") in {"product", "gallery"}
    ]
    selected = [
        image
        for image in actual
        if selected_image_ids and int(image["id"]) in selected_image_ids
    ]
    if not selected:
        selected = actual
    if not selected:
        return []
    return [str(image["image_path"]) for image in selected]
