from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app.database as database
from PIL import Image
from app.services.publish_draft import build_publish_draft
from app.services.xianyu_collection import (
    EDITOR_DETAIL_SCRIPT,
    classify_list_item,
    detect_lead_risks,
    clean_description,
    is_low_resolution_image,
    normalize_image_url,
    parse_price_range,
    parse_stock,
    should_collect_detail,
)
from app.xianyu_content import is_xianyu_platform_boilerplate


class XianyuTransferTests(unittest.TestCase):
    def test_editor_image_extraction_checks_lazy_urls_without_global_resources(self) -> None:
        self.assertIn("data-lazy-src", EDITOR_DETAIL_SCRIPT)
        self.assertNotIn("performance.getEntriesByType('resource')", EDITOR_DETAIL_SCRIPT)
        self.assertNotIn("document.documentElement.innerHTML", EDITOR_DETAIL_SCRIPT)

    def test_editor_thumbnail_url_is_normalized_to_original_asset(self) -> None:
        url = (
            "https://img.alicdn.com/bao/uploaded/i2/2648975965/"
            "O1CN01abc_!!4611686018427382365-53-xy_item.heic_170x10000Q90.jpg_.webp"
        )

        self.assertEqual(
            normalize_image_url(url),
            "https://img.alicdn.com/bao/uploaded/i2/2648975965/"
            "O1CN01abc_!!4611686018427382365-53-xy_item.heic",
        )

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(database, "DB_PATH", Path(self.temp_dir.name) / "products.db")
        self.db_patch.start()
        database.init_db()

    def tearDown(self) -> None:
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def test_list_filter_rules_are_exact(self) -> None:
        self.assertEqual(classify_list_item({"title": "普通商品", "stock": None})[0], "eligible")
        self.assertEqual(classify_list_item({"title": "普通商品", "stock": 0})[0], "eligible")
        self.assertEqual(classify_list_item({"title": "【专拍】买家姓名", "stock": 1})[0], "excluded_special")
        self.assertEqual(classify_list_item({"title": "普通现货", "stock": 2})[0], "eligible")
        self.assertIsNone(parse_stock("-"))
        self.assertEqual(parse_stock("28"), 28)
        self.assertEqual(parse_price_range("¥46.00~230.00"), (46.0, 230.0))

    def test_manual_selection_allows_everything_except_exact_special_listing(self) -> None:
        account = database.create_xianyu_account("来源账号", "source")
        batch = database.create_collection_batch(account)
        selectable = []
        for index in range(12):
            payload = sample_item(f"1000000001{index:02d}")
            payload.update(status="incomplete", missing_fields=["detail"])
            selectable.append(database.upsert_collected_item(batch, account, payload))
        special = sample_item("1000000001999")
        special.update(title="【专拍】一次性链接", status="excluded_special")
        special_id = database.upsert_collected_item(batch, account, special)

        selected = database.set_trial_items(batch, [*selectable, special_id])

        self.assertEqual(selected, selectable)
        self.assertEqual(len(selected), 12)

    def test_selected_detail_reset_marks_only_checked_rows_for_refresh(self) -> None:
        account = database.create_xianyu_account("来源账号", "source")
        batch = database.create_collection_batch(account)
        first = database.upsert_collected_item(batch, account, sample_item("1000000003001"))
        second = database.upsert_collected_item(batch, account, sample_item("1000000003002"))
        database.set_trial_items(batch, [second])

        reset = database.reset_trial_item_details(batch)

        self.assertEqual(reset, 1)
        self.assertEqual(database.get_collected_item(first)["status"], "eligible")
        refreshed = database.get_collected_item(second)
        self.assertEqual(refreshed["status"], "incomplete")
        self.assertEqual(refreshed["exclusion_reason"], "等待详情重新采集")
        self.assertFalse(should_collect_detail(database.get_collected_item(first), selected_refresh=True))
        self.assertTrue(should_collect_detail(refreshed, selected_refresh=True))

    def test_old_no_stock_and_risk_rows_are_reopened_for_manual_selection(self) -> None:
        account = database.create_xianyu_account("来源账号", "source")
        batch = database.create_collection_batch(account)
        no_stock = sample_item("1000000002001")
        no_stock.update(status="excluded_no_stock", missing_fields=[])
        no_stock_id = database.upsert_collected_item(batch, account, no_stock)
        no_stock_special = sample_item("1000000002003")
        no_stock_special.update(
            title="【专拍】无库存一次性链接",
            status="excluded_no_stock",
            missing_fields=[],
        )
        no_stock_special_id = database.upsert_collected_item(batch, account, no_stock_special)
        risk = sample_item("1000000002002")
        risk.update(status="risk_quarantined", risk_flags=["wechat"])
        risk_id = database.upsert_collected_item(batch, account, risk)

        database.apply_manual_selection_policy(batch)

        self.assertEqual(database.get_collected_item(no_stock_id)["status"], "incomplete")
        self.assertEqual(database.get_collected_item(risk_id)["status"], "eligible")
        self.assertEqual(database.get_collected_item(no_stock_special_id)["status"], "excluded_special")

    def test_lead_generation_content_is_flagged_without_rewriting(self) -> None:
        description = "商品原文保持不变，加微信 abc123 或手机号 13800138000"
        flags = detect_lead_risks("普通商品", description)
        self.assertIn("phone", flags)
        self.assertIn("wechat", flags)
        self.assertTrue(description.endswith("13800138000"))

    def test_platform_intro_is_never_accepted_as_product_description(self) -> None:
        intro = (
            "闲鱼，中国领先的闲置二手交易平台，趣味生活社区，从最初的C2C交易，"
            "到用户在这里分享技能、兴趣与经验。"
        )
        self.assertTrue(is_xianyu_platform_boilerplate(intro))
        self.assertEqual(clean_description(intro), "")
        self.assertFalse(is_xianyu_platform_boilerplate("官方周边，现货包邮，每枚都有原袋"))

    def test_low_resolution_thumbnail_blocks_publish_draft(self) -> None:
        image_path = Path(self.temp_dir.name) / "thumbnail.webp"
        Image.new("RGB", (170, 226), "white").save(image_path, "WEBP")
        draft = build_publish_draft(
            {
                "id": 1,
                "manual_title": "测试商品",
                "manual_description": "测试文案",
                "price": 10,
                "stock": 1,
                "image_paths": ["/thumbnail.webp"],
                "publish_settings": {"category": "其他闲置"},
            },
            base_dir=Path(self.temp_dir.name),
        )
        self.assertFalse(draft["can_publish"])
        self.assertTrue(any("低清缩略图" in error for error in draft["errors"]))

    def test_collection_rejects_thumbnail_bytes(self) -> None:
        from io import BytesIO

        thumbnail = BytesIO()
        Image.new("RGB", (170, 226), "white").save(thumbnail, "WEBP")
        original = BytesIO()
        Image.new("RGB", (1440, 1920), "white").save(original, "JPEG")

        self.assertTrue(is_low_resolution_image(thumbnail.getvalue()))
        self.assertFalse(is_low_resolution_image(original.getvalue()))

    def test_account_profiles_and_source_items_are_unique(self) -> None:
        account_a = database.create_xianyu_account("账号 A", "source")
        account_b = database.create_xianyu_account("账号 B", "target")
        self.assertEqual(database.get_xianyu_account(account_a)["profile_key"], f"account-{account_a}")
        self.assertEqual(database.get_xianyu_account(account_b)["profile_key"], f"account-{account_b}")

        batch = database.create_collection_batch(account_a)
        self.assertEqual(database.get_collection_batch(batch)["detail_limit"], 8)
        database.update_collection_batch(batch, detail_limit=0)
        self.assertEqual(database.get_collection_batch(batch)["detail_limit"], 0)
        payload = sample_item("1000000000001")
        first_id = database.upsert_collected_item(batch, account_a, payload)
        payload["title"] = "更新后的标题"
        second_id = database.upsert_collected_item(batch, account_a, payload)
        self.assertEqual(first_id, second_id)
        self.assertEqual(database.get_collected_item(first_id)["title"], "更新后的标题")

    def test_import_preserves_specs_and_deduplicates(self) -> None:
        account = database.create_xianyu_account("来源账号", "source")
        batch = database.create_collection_batch(account)
        item_id = database.upsert_collected_item(batch, account, sample_item("1000000000002"))

        product_id, created = database.import_collected_item(item_id, trial=True)
        duplicated_id, duplicated_created = database.import_collected_item(item_id, trial=True)

        self.assertTrue(created)
        self.assertFalse(duplicated_created)
        self.assertEqual(duplicated_id, product_id)
        product = database.get_product(product_id)
        self.assertEqual(product["source_item_id"], "1000000000002")
        self.assertEqual(product["publish_settings"]["shipping_mode"], "包邮")
        self.assertEqual(len(database.list_spec_groups(product_id)), 1)
        self.assertEqual(len(database.list_skus(product_id)), 2)

        incomplete = sample_item("1000000000002")
        incomplete.update(status="incomplete", missing_fields=["high_resolution_images"])
        database.upsert_collected_item(batch, account, incomplete)
        self.assertEqual(database.get_collected_item(item_id)["status"], "incomplete")

    def test_existing_product_is_refreshed_from_current_collected_snapshot(self) -> None:
        account = database.create_xianyu_account("来源账号", "source")
        batch = database.create_collection_batch(account)
        source_item_id = "1000000000099"
        stale_id = database.create_product(
            name="旧商品",
            price=1,
            stock=1,
            description="错误旧文案",
            image_paths=[],
            manual_description="错误旧文案",
            source_account_id=account,
            source_item_id=source_item_id,
        )
        item_id = database.upsert_collected_item(batch, account, sample_item(source_item_id))

        product_id, created = database.import_collected_item(item_id, trial=True)

        self.assertFalse(created)
        self.assertEqual(product_id, stale_id)
        refreshed = database.get_product(product_id)
        self.assertEqual(refreshed["manual_description"], "原始商品描述")
        self.assertEqual(refreshed["description"], "原始商品描述")

    def test_full_import_requires_five_published_trial_items(self) -> None:
        source = database.create_xianyu_account("来源", "source")
        target = database.create_xianyu_account("目标", "target")
        batch = database.create_collection_batch(source)
        collected_ids = []
        for index in range(5):
            item_id = database.upsert_collected_item(batch, source, sample_item(f"10000000001{index}"))
            collected_ids.append(item_id)
        database.set_trial_items(batch, collected_ids)

        allowed, _ = database.batch_trial_gate(batch)
        self.assertFalse(allowed)

        for item_id in collected_ids:
            product_id, _ = database.import_collected_item(item_id, trial=True)
            job_id = database.create_publish_job(product_id, target)
            database.update_publish_job(job_id, "published", {"target_item_id": f"200{item_id}"})

        allowed, reason = database.batch_trial_gate(batch)
        self.assertTrue(allowed)
        self.assertEqual(reason, "")


def sample_item(source_item_id: str) -> dict:
    return {
        "source_item_id": source_item_id,
        "source_url": f"https://www.goofish.com/item?id={source_item_id}",
        "title": "多规格测试商品",
        "description": "原始商品描述",
        "price_min": 10,
        "price_max": 20,
        "stock": 5,
        "status": "eligible",
        "image_paths": ["/uploads/example.jpg"],
        "spec_groups": [{"name": "角色", "values": ["A", "B"]}],
        "sku_items": [
            {"name": "A", "spec_values": {"角色": "A"}, "price": 10, "stock": 2},
            {"name": "B", "spec_values": {"角色": "B"}, "price": 20, "stock": 3},
        ],
        "publish_settings": {"category": "其他闲置", "shipping_mode": "包邮"},
    }


if __name__ == "__main__":
    unittest.main()
