from __future__ import annotations

import argparse
import json
from pathlib import Path

from product_image_tool.cropper import crop_image, iter_image_paths
from product_image_tool.gpt_locator import crop_product_with_gpt, locate_product_with_gpt
from product_image_tool.poster_item_cropper import crop_poster_item


def main() -> None:
    parser = argparse.ArgumentParser(description="Detect and crop product blocks from images.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    crop_parser = subparsers.add_parser("crop", help="Crop product blocks from one image or a directory.")
    crop_parser.add_argument("--input", required=True, type=Path, help="Input image path or directory.")
    crop_parser.add_argument("--output", required=True, type=Path, help="Output directory for cropped images.")
    crop_parser.add_argument("--min-area-ratio", default=0.008, type=float)
    crop_parser.add_argument("--padding", default=18, type=int)
    crop_parser.add_argument("--merge-gap", default=18, type=int)

    poster_parser = subparsers.add_parser("poster-item", help="Crop one named product item from a poster image.")
    poster_parser.add_argument("--input", required=True, type=Path, help="Input poster image path.")
    poster_parser.add_argument("--output", required=True, type=Path, help="Output directory for cropped item.")
    poster_parser.add_argument("--product-name", help="Product name from Feishu or local catalog.")
    poster_parser.add_argument("--product-name-file", type=Path, help="UTF-8 text file containing the product name.")

    gpt_parser = subparsers.add_parser("gpt-locate", help="Use GPT vision to locate one named product in an image.")
    gpt_parser.add_argument("--input", required=True, type=Path, help="Input poster image path.")
    gpt_parser.add_argument("--product-name", help="Product name from Feishu or local catalog.")
    gpt_parser.add_argument("--product-name-file", type=Path, help="UTF-8 text file containing the product name.")
    gpt_parser.add_argument("--model", help="OpenAI vision-capable model. Defaults to OPENAI_VISION_MODEL or gpt-5.5.")
    gpt_parser.add_argument("--detail", default="original", choices=["low", "high", "original", "auto"])

    gpt_crop_parser = subparsers.add_parser("gpt-crop", help="Use GPT vision to locate and crop one named product.")
    gpt_crop_parser.add_argument("--input", required=True, type=Path, help="Input poster image path.")
    gpt_crop_parser.add_argument("--output", required=True, type=Path, help="Output directory for cropped item.")
    gpt_crop_parser.add_argument("--product-name", help="Product name from Feishu or local catalog.")
    gpt_crop_parser.add_argument("--product-name-file", type=Path, help="UTF-8 text file containing the product name.")
    gpt_crop_parser.add_argument("--model", help="OpenAI vision-capable model. Defaults to OPENAI_VISION_MODEL or gpt-5.5.")
    gpt_crop_parser.add_argument("--detail", default="original", choices=["low", "high", "original", "auto"])
    gpt_crop_parser.add_argument("--min-confidence", default=0.70, type=float)
    gpt_crop_parser.add_argument("--padding", default=0, type=int)

    args = parser.parse_args()
    if args.command == "crop":
        run_crop(args)
    elif args.command == "poster-item":
        run_poster_item(args)
    elif args.command == "gpt-locate":
        run_gpt_locate(args)
    elif args.command == "gpt-crop":
        run_gpt_crop(args)


def run_crop(args: argparse.Namespace) -> None:
    image_paths = iter_image_paths(args.input)
    if not image_paths:
        raise SystemExit(f"No supported images found: {args.input}")

    all_results = []
    for image_path in image_paths:
        image_output_dir = args.output / image_path.stem if args.input.is_dir() else args.output
        results = crop_image(
            image_path=image_path,
            output_dir=image_output_dir,
            min_area_ratio=args.min_area_ratio,
            padding=args.padding,
            merge_gap=args.merge_gap,
        )
        all_results.extend(result.to_dict() for result in results)
        print(f"{image_path}: {len(results)} crops")

    args.output.mkdir(parents=True, exist_ok=True)
    manifest_path = args.output / "manifest.json"
    manifest_path.write_text(
        json.dumps({"items": all_results}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"manifest: {manifest_path}")


def run_poster_item(args: argparse.Namespace) -> None:
    product_name = _read_product_name(args)
    result = crop_poster_item(args.input, args.output, product_name)
    manifest_path = args.output / "manifest.json"
    manifest_path.write_text(
        json.dumps({"items": [result.to_dict()]}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"crop: {result.output_path}")
    print(f"manifest: {manifest_path}")


def run_gpt_locate(args: argparse.Namespace) -> None:
    product_name = _read_product_name(args)
    location = locate_product_with_gpt(
        image_path=args.input,
        product_name=product_name,
        model=args.model,
        detail=args.detail,
    )
    print(json.dumps(location.to_dict(), ensure_ascii=False, indent=2))


def run_gpt_crop(args: argparse.Namespace) -> None:
    product_name = _read_product_name(args)
    result = crop_product_with_gpt(
        image_path=args.input,
        output_dir=args.output,
        product_name=product_name,
        model=args.model,
        detail=args.detail,
        min_confidence=args.min_confidence,
        padding=args.padding,
    )
    manifest_path = args.output / "manifest.json"
    manifest_path.write_text(
        json.dumps({"items": [result.to_dict()]}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"crop: {result.output_path}")
    print(f"debug: {result.debug_path}")
    print(f"manifest: {manifest_path}")


def _read_product_name(args: argparse.Namespace) -> str:
    product_name = getattr(args, "product_name", None)
    product_name_file = getattr(args, "product_name_file", None)
    if product_name_file:
        product_name = product_name_file.read_text(encoding="utf-8").strip()
    if not product_name:
        raise SystemExit("Either --product-name or --product-name-file is required.")
    return product_name


if __name__ == "__main__":
    main()
