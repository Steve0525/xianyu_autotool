from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np


@dataclass(frozen=True)
class ImageMatch:
    candidate_path: str
    score: float


def rank_similar_images(query_path: Path, candidate_paths: list[Path], limit: int = 5) -> list[ImageMatch]:
    query_vector = _image_histogram(query_path)
    matches: list[ImageMatch] = []
    for candidate_path in candidate_paths:
        candidate_vector = _image_histogram(candidate_path)
        score = float(cv2.compareHist(query_vector, candidate_vector, cv2.HISTCMP_CORREL))
        matches.append(ImageMatch(candidate_path=str(candidate_path), score=score))
    return sorted(matches, key=lambda match: match.score, reverse=True)[:limit]


def _image_histogram(image_path: Path) -> np.ndarray:
    raw = np.fromfile(str(image_path), dtype=np.uint8)
    image = cv2.imdecode(raw, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"Cannot read image: {image_path}")
    hsv = cv2.cvtColor(cv2.resize(image, (256, 256)), cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [32, 32], [0, 180, 0, 256])
    cv2.normalize(hist, hist)
    return hist

