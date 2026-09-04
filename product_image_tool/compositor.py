from __future__ import annotations

from pathlib import Path

from PIL import Image


def paste_image(
    base_path: Path,
    overlay_path: Path,
    output_path: Path,
    box: tuple[int, int, int, int],
) -> None:
    """Paste an overlay image into a target box on a base image."""
    base = Image.open(base_path).convert("RGBA")
    overlay = Image.open(overlay_path).convert("RGBA")
    left, top, right, bottom = box
    resized = overlay.resize((right - left, bottom - top), Image.Resampling.LANCZOS)
    base.alpha_composite(resized, dest=(left, top))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    base.convert("RGB").save(output_path)

