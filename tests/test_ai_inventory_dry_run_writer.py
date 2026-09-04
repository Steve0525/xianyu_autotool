import json
import unittest
from pathlib import Path

from scripts.ai_inventory.draft_builder import build_drafts, load_fixture
from scripts.ai_inventory.dry_run_writer import build_official_dry_run
from scripts.ai_inventory.process_purchase_task import apply_draft_overrides
from scripts.ai_inventory.sku_matcher import SkuMatcher, sku_records_from_fixture


FIXTURES = Path(__file__).parent / "fixtures"


class DryRunWriterTests(unittest.TestCase):
    def dry_run(self, name):
        task, fixture = load_fixture(FIXTURES / name)
        result = build_drafts(task, SkuMatcher(sku_records_from_fixture(fixture)))
        apply_draft_overrides(result.inbound_drafts, fixture.get("draft_overrides", {}))
        return build_official_dry_run(result, fixture.get("existing_official_keys", {}))

    def test_existing_sku_generates_official_payloads(self):
        result = self.dry_run("purchase_receipt_existing_sku.json")
        self.assertTrue(result["can_create_official_records"])
        self.assertEqual(result["summary"]["official_purchase_records_to_create"], 1)
        self.assertEqual(result["summary"]["official_inbound_records_to_create"], 1)
        self.assertEqual(result["sku_links"][0]["sku_record_id"], "rec_sku_madoka_stand")

    def test_amount_mismatch_blocks_official_payloads(self):
        result = self.dry_run("purchase_receipt_amount_mismatch.json")
        self.assertFalse(result["can_create_official_records"])
        self.assertIn("存在阻断异常", result["skip_reasons"])

    def test_duplicate_approved_does_not_create_again(self):
        result = self.dry_run("purchase_receipt_duplicate_approved.json")
        self.assertFalse(result["can_create_official_records"])
        self.assertEqual(result["summary"]["official_purchase_records_to_create"], 0)
        self.assertTrue(any("已经关联正式采购记录" in reason for reason in result["skip_reasons"]))


if __name__ == "__main__":
    unittest.main()

