import json
import unittest
from pathlib import Path

from scripts.ai_inventory.draft_builder import load_fixture
from scripts.ai_inventory.sku_matcher import SkuMatcher, sku_records_from_fixture


FIXTURES = Path(__file__).parent / "fixtures"


class SkuMatcherTests(unittest.TestCase):
    def load_match(self, name):
        task, fixture = load_fixture(FIXTURES / name)
        matcher = SkuMatcher(sku_records_from_fixture(fixture))
        return matcher.match(task.items[0], task.activity_name)

    def test_existing_sku_high_confidence(self):
        result = self.load_match("purchase_receipt_existing_sku.json")
        self.assertEqual(result.status, "高置信唯一")
        self.assertGreaterEqual(result.score, 85)
        self.assertEqual(result.recommended_sku.sku.record_id, "rec_sku_madoka_stand")

    def test_new_sku_low_confidence(self):
        result = self.load_match("purchase_receipt_new_sku.json")
        self.assertEqual(result.status, "低置信新品")
        self.assertLess(result.score, 60)

    def test_multi_candidate_exception_status(self):
        result = self.load_match("purchase_receipt_multi_candidate.json")
        self.assertEqual(result.status, "多候选异常")
        self.assertGreaterEqual(len([c for c in result.candidates if c.score >= 60]), 2)


if __name__ == "__main__":
    unittest.main()

