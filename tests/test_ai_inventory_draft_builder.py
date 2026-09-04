import unittest
from pathlib import Path

from scripts.ai_inventory.draft_builder import build_drafts, load_fixture
from scripts.ai_inventory.sku_matcher import SkuMatcher, sku_records_from_fixture


FIXTURES = Path(__file__).parent / "fixtures"


class DraftBuilderTests(unittest.TestCase):
    def build(self, name):
        task, fixture = load_fixture(FIXTURES / name)
        return build_drafts(task, SkuMatcher(sku_records_from_fixture(fixture)))

    def test_new_sku_creates_sku_draft(self):
        result = self.build("purchase_receipt_new_sku.json")
        self.assertEqual(len(result.sku_drafts), 1)
        self.assertEqual(result.inbound_drafts[0]["SKU匹配状态"], "低置信新品")

    def test_multi_candidate_creates_exception(self):
        result = self.build("purchase_receipt_multi_candidate.json")
        self.assertTrue(any(exc.exception_type == "SKU多候选" for exc in result.exceptions))

    def test_amount_mismatch_creates_exception(self):
        result = self.build("purchase_receipt_amount_mismatch.json")
        self.assertFalse(result.amount_check["ok"])
        self.assertTrue(any(exc.exception_type == "小票总额不一致" for exc in result.exceptions))


if __name__ == "__main__":
    unittest.main()

