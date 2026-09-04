from __future__ import annotations

import base64
import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw


DEFAULT_MODEL = "gpt-5.5"
DEFAULT_DETAIL = "original"


@dataclass(frozen=True)
class Box:
    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    def clamp(self, image_width: int, image_height: int) -> "Box":
        left = max(0, min(self.x, image_width - 1))
        top = max(0, min(self.y, image_height - 1))
        right = max(left + 1, min(self.right, image_width))
        bottom = max(top + 1, min(self.bottom, image_height))
        return Box(left, top, right - left, bottom - top)

    def pad(self, image_width: int, image_height: int, padding: int) -> "Box":
        return Box(
            self.x - padding,
            self.y - padding,
            self.width + padding * 2,
            self.height + padding * 2,
        ).clamp(image_width, image_height)

    def to_dict(self) -> dict[str, int]:
        return asdict(self)


@dataclass(frozen=True)
class GptLocation:
    found: bool
    target_name: str
    box: Box | None
    confidence: float
    reasoning_summary: str
    visual_evidence: str
    raw_response: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "found": self.found,
            "target_name": self.target_name,
            "box": self.box.to_dict() if self.box else None,
            "confidence": self.confidence,
            "reasoning_summary": self.reasoning_summary,
            "visual_evidence": self.visual_evidence,
            "raw_response": self.raw_response,
        }


@dataclass(frozen=True)
class GptCropResult:
    source_path: str
    output_path: str
    debug_path: str
    product_name: str
    model: str
    detail: str
    location: GptLocation

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_path": self.source_path,
            "output_path": self.output_path,
            "debug_path": self.debug_path,
            "product_name": self.product_name,
            "model": self.model,
            "detail": self.detail,
            "location": self.location.to_dict(),
        }


def locate_product_with_gpt(
    image_path: Path,
    product_name: str,
    model: str | None = None,
    detail: str = DEFAULT_DETAIL,
) -> GptLocation:
    from openai import OpenAI

    model = model or os.environ.get("OPENAI_VISION_MODEL") or DEFAULT_MODEL
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "OPENAI_API_KEY is not set. Set it first, for example: "
            '$env:OPENAI_API_KEY="sk-..."'
        )
    image = Image.open(image_path)
    image_width, image_height = image.size
    prompt = _build_prompt(product_name, image_width, image_height)

    client = OpenAI(api_key=api_key)
    response = client.responses.create(
        model=model,
        input=[
            {
                "role": "user",
                "content": [
                    {"type": "input_text", "text": prompt},
                    {
                        "type": "input_image",
                        "image_url": _image_data_url(image_path),
                        "detail": detail,
                    },
                ],
            }
        ],
        text={
            "format": {
                "type": "json_schema",
                "name": "product_location",
                "strict": True,
                "schema": _location_schema(),
            }
        },
    )
    payload = _extract_json(response)
    return _parse_location(payload, image_width, image_height)


def crop_product_with_gpt(
    image_path: Path,
    output_dir: Path,
    product_name: str,
    model: str | None = None,
    detail: str = DEFAULT_DETAIL,
    min_confidence: float = 0.70,
    padding: int = 0,
) -> GptCropResult:
    output_dir.mkdir(parents=True, exist_ok=True)
    model = model or os.environ.get("OPENAI_VISION_MODEL") or DEFAULT_MODEL
    location = locate_product_with_gpt(image_path, product_name, model=model, detail=detail)

    image = Image.open(image_path).convert("RGB")
    image_width, image_height = image.size
    if not location.found or location.box is None:
        raise ValueError(f"GPT did not find the product: {location.reasoning_summary}")
    if location.confidence < min_confidence:
        raise ValueError(
            f"GPT confidence {location.confidence:.2f} is below threshold {min_confidence:.2f}: "
            f"{location.reasoning_summary}"
        )

    box = location.box.pad(image_width, image_height, padding)
    safe_name = _safe_filename(product_name)
    output_path = output_dir / f"{image_path.stem}__gpt__{safe_name}.png"
    debug_path = output_dir / f"{image_path.stem}__gpt__{safe_name}__debug.png"

    image.crop((box.x, box.y, box.right, box.bottom)).save(output_path)
    _save_debug_image(image, box, debug_path)

    adjusted_location = GptLocation(
        found=location.found,
        target_name=location.target_name,
        box=box,
        confidence=location.confidence,
        reasoning_summary=location.reasoning_summary,
        visual_evidence=location.visual_evidence,
        raw_response=location.raw_response,
    )
    return GptCropResult(
        source_path=str(image_path),
        output_path=str(output_path),
        debug_path=str(debug_path),
        product_name=product_name,
        model=model,
        detail=detail,
        location=adjusted_location,
    )


def _build_prompt(product_name: str, image_width: int, image_height: int) -> str:
    return f"""
You are locating a specific merchandise item inside a dense anime goods poster.

Original image size:
- width: {image_width}px
- height: {image_height}px

Target product name from the catalog:
{product_name}

Task:
Find the single visual item in the poster that best matches the target product.
Return one bounding box in ORIGINAL IMAGE PIXEL COORDINATES.

Important:
- Use the product name to infer the series, product type, character, color, and variant.
- Include the complete product visual and its small label if it belongs to that item.
- Exclude neighboring products, section headers, price text, dates, logos, and unrelated notes.
- If the target is one item in a row of variants, choose only that one variant.
- The box should be tight enough for product-image cropping, but not cut off transparent edges,
  stands, bases, labels, decorations, or visible accessories that belong to the item.
- If you cannot reliably identify the target, set found=false and confidence below 0.5.
""".strip()


def _location_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "found",
            "target_name",
            "box",
            "confidence",
            "reasoning_summary",
            "visual_evidence",
        ],
        "properties": {
            "found": {"type": "boolean"},
            "target_name": {"type": "string"},
            "box": {
                "anyOf": [
                    {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["x", "y", "width", "height"],
                        "properties": {
                            "x": {"type": "integer"},
                            "y": {"type": "integer"},
                            "width": {"type": "integer"},
                            "height": {"type": "integer"},
                        },
                    },
                    {"type": "null"},
                ]
            },
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "reasoning_summary": {"type": "string"},
            "visual_evidence": {"type": "string"},
        },
    }


def _image_data_url(image_path: Path) -> str:
    suffix = image_path.suffix.lower()
    mime_type = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }.get(suffix, "image/png")
    encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
    return f"data:{mime_type};base64,{encoded}"


def _extract_json(response: Any) -> dict[str, Any]:
    output_text = getattr(response, "output_text", None)
    if output_text:
        return json.loads(output_text)

    if hasattr(response, "model_dump"):
        dumped = response.model_dump()
    else:
        dumped = json.loads(response.model_dump_json())
    for item in dumped.get("output", []):
        for content in item.get("content", []):
            text = content.get("text")
            if text:
                return json.loads(text)
    raise ValueError("Could not extract JSON from OpenAI response.")


def _parse_location(payload: dict[str, Any], image_width: int, image_height: int) -> GptLocation:
    box_payload = payload.get("box")
    box = None
    if box_payload:
        box = Box(
            x=int(box_payload["x"]),
            y=int(box_payload["y"]),
            width=int(box_payload["width"]),
            height=int(box_payload["height"]),
        ).clamp(image_width, image_height)
    return GptLocation(
        found=bool(payload.get("found")),
        target_name=str(payload.get("target_name") or ""),
        box=box,
        confidence=float(payload.get("confidence") or 0),
        reasoning_summary=str(payload.get("reasoning_summary") or ""),
        visual_evidence=str(payload.get("visual_evidence") or ""),
        raw_response=payload,
    )


def _save_debug_image(image: Image.Image, box: Box, debug_path: Path) -> None:
    debug = image.copy()
    draw = ImageDraw.Draw(debug)
    stroke = max(3, round(min(image.size) * 0.004))
    for offset in range(stroke):
        draw.rectangle(
            (box.x - offset, box.y - offset, box.right + offset, box.bottom + offset),
            outline=(255, 0, 0),
        )
    debug.save(debug_path)


def _safe_filename(value: str) -> str:
    cleaned = "".join(char if char.isalnum() or char in "-_." else "_" for char in value)
    return cleaned[:96].strip("_") or "product"
