from __future__ import annotations

import json
import unittest
from pathlib import Path

from app.services.activity_builder import (
    PricingRule,
    build_chatgpt_activity_batches,
    build_chatgpt_activity_prompt,
    complete_activity_item_name,
    normalize_extracted_items,
    parse_chatgpt_activity_payload,
    parse_chatgpt_activity_result,
    pricing_explanation,
    suggest_price,
)


class ActivityPricingTests(unittest.TestCase):
    def test_suggest_price_applies_rule_and_rounds_up(self) -> None:
        rule = PricingRule(markup_rate=0.15, fixed_fee=5, shipping_fee=8, round_to=1)

        self.assertEqual(suggest_price(44, rule), 64)
        self.assertIn("原价 ¥44", pricing_explanation(44, rule, 64))

    def test_suggest_price_supports_custom_rounding_unit(self) -> None:
        rule = PricingRule(markup_rate=0.1, fixed_fee=0, shipping_fee=0, round_to=5)

        self.assertEqual(suggest_price(41, rule), 50)

    def test_default_rule_matches_golden_listing_and_combo_counts_each_item(self) -> None:
        rule = PricingRule()

        self.assertEqual(suggest_price(22, rule), 32)
        self.assertEqual(suggest_price(50, rule, component_count=2), 70)

    def test_all_golden_listing_prices_follow_default_rule(self) -> None:
        fixture_path = Path(__file__).parent / "fixtures" / "activity_listing_1068788142483.json"
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))

        for sku in fixture["skus"]:
            self.assertEqual(
                suggest_price(
                    sku["original_price"],
                    PricingRule(),
                    sku["component_count"],
                ),
                sku["price"],
                sku["name"],
            )


class ActivityExtractionNormalizationTests(unittest.TestCase):
    def test_item_name_contains_character_and_product_type(self) -> None:
        self.assertEqual(
            complete_activity_item_name("糖糖款", "糖糖", "亚克力流麻"),
            "糖糖亚克力流麻",
        )
        items = normalize_extracted_items(
            [
                {
                    "series_name": "快闪系列",
                    "item_name": "糖糖款",
                    "character_name": "糖糖",
                    "product_type": "亚克力流麻",
                    "original_price": 88,
                },
                {
                    "series_name": "快闪系列",
                    "item_name": "糖糖款",
                    "character_name": "糖糖",
                    "product_type": "徽章",
                    "original_price": 20,
                },
            ]
        )
        self.assertEqual(
            {item["item_name"] for item in items},
            {"糖糖亚克力流麻", "糖糖徽章"},
        )
        self.assertEqual({item["spec_name"] for item in items}, {"商品类型"})

    def test_chatgpt_prompt_and_code_fenced_result_use_image_ids(self) -> None:
        prompt = build_chatgpt_activity_prompt(
            [
                {
                    "id": 7,
                    "image_kind": "product",
                    "original_filename": "实拍图.png",
                    "image_path": "/uploads/photo.png",
                }
            ],
            event_name="测试活动",
        )
        self.assertIn("图片 I7", prompt)
        [item] = parse_chatgpt_activity_result(
            """```json
            {"items":[{"series_name":"系列","item_name":"角色款","original_price":22,
            "source_image_ids":["I7"],"confidence":0.9,"needs_review":false}]}
            ```""",
            valid_image_ids={7},
        )
        self.assertEqual(item["source_image_ids"], [7])
        self.assertEqual(item["original_price"], 22)

    def test_chatgpt_batches_never_exceed_twenty_images_and_finish_with_full_json_prompt(self) -> None:
        images = [
            {
                "id": image_id,
                "image_kind": "product" if image_id <= 3 else "reference",
                "original_filename": f"image-{image_id}.png",
                "image_path": f"/uploads/image-{image_id}.png",
            }
            for image_id in range(1, 49)
        ]

        batches = build_chatgpt_activity_batches(images, event_name="测试活动")

        self.assertEqual([len(batch["images"]) for batch in batches], [20, 20, 8])
        self.assertIn("只回复“已记录第 1 批”", batches[0]["prompt"])
        self.assertIn("最后一批（第 3/3 批）", batches[-1]["prompt"])
        self.assertIn("\"sku_pool\"", batches[-1]["prompt"])
        self.assertIn("\"groups\"", batches[-1]["prompt"])
        self.assertIn("图片 I1", batches[-1]["prompt"])
        self.assertIn("图片 I48", batches[-1]["prompt"])

    def test_new_payload_keeps_one_complete_pool_and_maps_groups(self) -> None:
        payload = parse_chatgpt_activity_payload(
            json.dumps(
                {
                    "sku_pool": [
                        {
                            "sku_key": "sku_1",
                            "series_name": "测试系列",
                            "item_name": "角色徽章",
                            "character_name": "角色",
                            "product_type": "徽章",
                            "spec_name": "商品类型",
                            "original_price": 20,
                            "stock": 1,
                            "component_count": 1,
                            "source_image_ids": [1],
                            "sku_image_ids": [2],
                            "evidence": "价目与单品图对应",
                            "confidence": 0.95,
                            "needs_review": False,
                        }
                    ],
                    "groups": [
                        {"group_key": "all", "group_name": "全部商品", "sku_keys": ["sku_1"]}
                    ],
                },
                ensure_ascii=False,
            ),
            valid_image_ids={1, 2},
        )

        self.assertEqual(len(payload["items"]), 1)
        self.assertEqual(payload["items"][0]["group_name"], "全部商品")
        self.assertEqual(payload["items"][0]["sku_image_ids"], [2])

    def test_normalization_deduplicates_and_marks_unknown_price_for_review(self) -> None:
        items = normalize_extracted_items(
            [
                {
                    "series_name": "亚克力系列",
                    "item_name": "角色 A",
                    "character_name": "A",
                    "product_type": "立牌",
                    "spec_name": "款式",
                    "original_price": 0,
                    "stock": 1,
                    "source_image_ids": [1, 99],
                    "evidence": "价目图未看清",
                    "confidence": 0.9,
                    "needs_review": False,
                },
                {
                    "series_name": "亚克力系列",
                    "item_name": "角色 A",
                    "original_price": 20,
                },
            ],
            valid_image_ids={1, 2},
        )

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source_image_ids"], [1])
        self.assertTrue(items[0]["needs_review"])

    def test_normalization_merges_duplicate_evidence_from_reference_batches(self) -> None:
        [item] = normalize_extracted_items(
            [
                {
                    "series_name": "予世新声",
                    "item_name": "爱弥斯套组",
                    "original_price": 0,
                    "source_image_ids": [5],
                    "confidence": 0.7,
                    "needs_review": True,
                },
                {
                    "series_name": "予世新声",
                    "item_name": "爱弥斯套组",
                    "product_type": "留声套组",
                    "original_price": 28,
                    "source_image_ids": [3, 8],
                    "confidence": 0.95,
                    "needs_review": False,
                },
            ]
        )

        self.assertEqual(item["original_price"], 28)
        self.assertEqual(item["source_image_ids"], [5, 3, 8])
        self.assertEqual(item["product_type"], "留声套组")

    def test_low_confidence_is_never_auto_approved(self) -> None:
        [item] = normalize_extracted_items(
            [
                {
                    "series_name": "徽章",
                    "item_name": "角色 B",
                    "original_price": 20,
                    "confidence": 0.5,
                    "needs_review": False,
                }
            ]
        )

        self.assertTrue(item["needs_review"])


if __name__ == "__main__":
    unittest.main()
