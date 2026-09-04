from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class CatalogImage:
    series_name: str
    sku_name: str
    image_path: Path
    source_record_id: str | None = None


def load_local_catalog(catalog_dir: Path) -> list[CatalogImage]:
    """Load a temporary local image catalog before the Feishu image fields are wired in."""
    items: list[CatalogImage] = []
    for series_dir in sorted(path for path in catalog_dir.iterdir() if path.is_dir()):
        for image_path in sorted(series_dir.rglob("*")):
            if image_path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp", ".bmp"}:
                continue
            items.append(
                CatalogImage(
                    series_name=series_dir.name,
                    sku_name=image_path.stem,
                    image_path=image_path,
                )
            )
    return items

