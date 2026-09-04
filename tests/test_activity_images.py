from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image

from app.services.activity_images import build_activity_listing_images


class ActivityListingImageTests(unittest.TestCase):
    def test_overview_and_originals_use_actual_photos_only(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            uploads = base / "uploads"
            uploads.mkdir()
            for name, color in (("one.jpg", "red"), ("two.jpg", "blue"), ("ref.jpg", "green")):
                Image.new("RGB", (640, 800), color).save(uploads / name)
            images = [
                {"id": 1, "image_kind": "product", "image_path": "/uploads/one.jpg"},
                {"id": 2, "image_kind": "product", "image_path": "/uploads/two.jpg"},
                {"id": 3, "image_kind": "reference", "image_path": "/uploads/ref.jpg"},
            ]

            paths = build_activity_listing_images(7, images, uploads)

            self.assertEqual(
                paths,
                [
                    "/uploads/activity-batch-7-overview.jpg",
                    "/uploads/one.jpg",
                    "/uploads/two.jpg",
                ],
            )
            self.assertTrue((uploads / "activity-batch-7-overview.jpg").exists())

    def test_more_than_nine_actual_photos_are_kept_for_final_selection(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            uploads = base / "uploads"
            uploads.mkdir()
            images = []
            for index in range(10):
                Image.new("RGB", (640, 800), "white").save(uploads / f"{index}.jpg")
                images.append(
                    {"id": index, "image_kind": "product", "image_path": f"/uploads/{index}.jpg"}
                )

            paths = build_activity_listing_images(1, images, uploads)

            self.assertEqual(len(paths), 11)
            self.assertEqual(paths[0], "/uploads/activity-batch-1-overview.jpg")
            self.assertEqual(paths[-1], "/uploads/9.jpg")


if __name__ == "__main__":
    unittest.main()
