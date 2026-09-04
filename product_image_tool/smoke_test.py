from __future__ import annotations

import shutil
from pathlib import Path

from PIL import Image, ImageDraw

from product_image_tool.cropper import crop_image


def main() -> None:
    work_dir = Path("data/product_image_tool_smoke")
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True)

    source_path = work_dir / "source.png"
    output_dir = work_dir / "crops"
    image = Image.new("RGB", (900, 420), "white")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((80, 80, 250, 310), radius=8, fill=(210, 40, 55))
    draw.rounded_rectangle((360, 70, 520, 320), radius=8, fill=(45, 120, 220))
    draw.rounded_rectangle((650, 95, 805, 300), radius=8, fill=(60, 170, 95))
    image.save(source_path)

    results = crop_image(source_path, output_dir, min_area_ratio=0.01, padding=10)
    if len(results) != 3:
        raise SystemExit(f"Expected 3 crops, got {len(results)}")
    print(f"ok: {len(results)} crops -> {output_dir}")


if __name__ == "__main__":
    main()

