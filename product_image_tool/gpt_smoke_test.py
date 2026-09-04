from __future__ import annotations

import shutil
from pathlib import Path

from PIL import Image, ImageDraw

from product_image_tool.gpt_locator import Box, GptLocation, _save_debug_image


def main() -> None:
    work_dir = Path("data/product_image_tool_gpt_smoke")
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True)

    source_path = work_dir / "poster.png"
    crop_path = work_dir / "crop.png"
    debug_path = work_dir / "debug.png"

    image = Image.new("RGB", (500, 360), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((120, 80, 260, 310), fill=(245, 210, 225), outline=(220, 90, 130), width=4)
    image.save(source_path)

    location = GptLocation(
        found=True,
        target_name="mock product",
        box=Box(120, 80, 140, 230),
        confidence=0.95,
        reasoning_summary="mock",
        visual_evidence="mock",
        raw_response={},
    )
    box = location.box
    if box is None:
        raise SystemExit("Expected a mock box.")

    image.crop((box.x, box.y, box.right, box.bottom)).save(crop_path)
    _save_debug_image(image, box, debug_path)

    if not crop_path.exists() or not debug_path.exists():
        raise SystemExit("Expected crop and debug files to be generated.")
    print(f"ok: {crop_path} {debug_path}")


if __name__ == "__main__":
    main()

