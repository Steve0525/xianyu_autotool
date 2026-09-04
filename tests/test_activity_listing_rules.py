from __future__ import annotations

import unittest

from app.main import build_activity_listing_sku_names


class ActivityListingRuleTests(unittest.TestCase):
    def test_blind_items_keep_product_type_in_sku_name(self) -> None:
        items = [
            {
                "id": 1,
                "item_name": "方徽章盲盒",
                "product_type": "方徽章",
                "series_name": "活动方徽章",
                "evidence": "全八款随机",
            },
            {
                "id": 2,
                "item_name": "镜面徽章盲抽",
                "product_type": "镜面徽章",
                "series_name": "活动镜面徽章",
                "evidence": "盲抽",
            },
        ]

        self.assertEqual(
            build_activity_listing_sku_names(items),
            {1: "方徽章盲抽", 2: "镜面徽章盲抽"},
        )

    def test_box_item_keeps_product_type_in_sku_name(self) -> None:
        item = {
            "id": 3,
            "item_name": "亚克力挂件整盒",
            "product_type": "亚克力挂件",
            "series_name": "活动亚克力挂件",
            "evidence": "整盒",
        }

        self.assertEqual(
            build_activity_listing_sku_names([item]),
            {3: "亚克力挂件端盒"},
        )


if __name__ == "__main__":
    unittest.main()
