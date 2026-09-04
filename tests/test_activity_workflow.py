from __future__ import annotations

import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from app import database
from app import main as main_module
from app.main import app


class ActivityWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        self.original_upload_dir = main_module.UPLOAD_DIR
        database.DB_PATH = Path(self.temp_dir.name) / "activity-test.db"
        main_module.UPLOAD_DIR = Path(self.temp_dir.name) / "uploads"
        main_module.UPLOAD_DIR.mkdir()
        database.init_db()
        self.client = TestClient(app)

    def tearDown(self) -> None:
        self.client.close()
        database.DB_PATH = self.original_db_path
        main_module.UPLOAD_DIR = self.original_upload_dir
        self.temp_dir.cleanup()

    def test_activity_listing_title_removes_repeated_contained_names(self) -> None:
        title = main_module.build_activity_listing_title(
            {
                "ip_name": "2026 主播女孩重度依赖快闪",
                "event_name": "2026 主播女孩重度依赖快闪",
            },
            "2026 主播女孩重度依赖快闪 - Q 版亚克力立牌",
            [{"product_type": "Q 版亚克力立牌"}],
        )

        self.assertEqual(
            title,
            "【现货包邮】2026 主播女孩重度依赖快闪 - Q 版亚克力立牌",
        )

    def test_activity_pages_render_and_approved_items_create_series_product(self) -> None:
        batch_id = database.create_activity_batch(
            name="测试活动批次",
            event_name="测试活动",
            ip_name="测试 IP",
        )
        batch = database.get_activity_batch(batch_id)
        Image.new("RGB", (800, 1000), "white").save(main_module.UPLOAD_DIR / "actual.jpg")
        actual_image_id = database.add_activity_image(
            batch_id,
            "/uploads/actual.jpg",
            "product",
            "actual.jpg",
        )
        database.replace_activity_items(
            batch_id,
            [
                {
                    "series_name": "亚克力系列",
                    "group_name": "亚克力系列",
                    "item_name": "角色 A",
                    "character_name": "A",
                    "product_type": "立牌",
                    "spec_name": "款式",
                    "original_price": 44,
                    "suggested_price": 56,
                    "stock": 2,
                    "source_image_ids": [actual_image_id],
                    "evidence": "资料图标价",
                    "confidence": 0.95,
                    "needs_review": False,
                    "approved": True,
                },
                {
                    "series_name": "亚克力系列",
                    "group_name": "亚克力系列",
                    "item_name": "角色 B",
                    "character_name": "B",
                    "product_type": "立牌",
                    "spec_name": "款式",
                    "original_price": 44,
                    "suggested_price": 56,
                    "stock": 1,
                    "source_image_ids": [actual_image_id],
                    "evidence": "资料图标价",
                    "confidence": 0.95,
                    "needs_review": False,
                    "approved": True,
                },
            ],
        )

        detail = self.client.get(f"/activities/{batch_id}")
        self.assertEqual(detail.status_code, 200)
        self.assertIn("测试活动批次", detail.text)

        offer = self.client.get(f"/activity-offers/{batch['share_token']}")
        self.assertEqual(offer.status_code, 200)
        self.assertIn("角色 A", offer.text)

        imported = self.client.post(
            f"/activities/{batch_id}/import",
            data={"group_mode": "by_category", "listing_source_mode": "sku_reference"},
            follow_redirects=False,
        )
        self.assertEqual(imported.status_code, 303)
        [product] = database.list_products()
        self.assertEqual(product["name"], "亚克力系列")
        self.assertEqual(product["stock"], 3)
        self.assertEqual(product["category"], "其他闲置")
        self.assertEqual(product["publish_settings"]["category"], "其他闲置")
        self.assertEqual(product["publish_settings"]["shipping_mode"], "包邮")
        self.assertEqual(
            product["publish_settings"]["service_options"],
            ["描述不符包邮退"],
        )
        self.assertEqual(product["image_paths"], ["/uploads/actual.jpg"])
        skus = database.list_skus(product["id"])
        self.assertEqual({sku["sku_name"] for sku in skus}, {"角色 A", "角色 B"})
        self.assertEqual({sku["price"] for sku in skus}, {56})

    def test_multiple_series_can_merge_into_one_product_with_distinct_skus(self) -> None:
        batch_id = database.create_activity_batch(
            name="多系列活动",
            event_name="测试快闪",
            ip_name="测试 IP",
        )
        Image.new("RGB", (800, 1000), "white").save(main_module.UPLOAD_DIR / "actual.jpg")
        actual_image_id = database.add_activity_image(
            batch_id,
            "/uploads/actual.jpg",
            "product",
            "actual.jpg",
        )
        database.replace_activity_items(
            batch_id,
            [
                {
                    "series_name": "亚克力系列",
                    "item_name": "角色 A 立牌",
                    "character_name": "角色 A",
                    "product_type": "立牌",
                    "spec_name": "商品类型",
                    "original_price": 49,
                    "suggested_price": 59,
                    "stock": 2,
                    "source_image_ids": [actual_image_id],
                    "evidence": "资料图标价",
                    "confidence": 0.95,
                    "needs_review": False,
                    "approved": True,
                },
                {
                    "series_name": "徽章系列",
                    "item_name": "角色 B 徽章",
                    "character_name": "角色 B",
                    "product_type": "徽章",
                    "spec_name": "商品类型",
                    "original_price": 22,
                    "suggested_price": 32,
                    "stock": 3,
                    "source_image_ids": [actual_image_id],
                    "evidence": "资料图标价",
                    "confidence": 0.95,
                    "needs_review": False,
                    "approved": True,
                },
            ],
        )

        detail = self.client.get(f"/activities/{batch_id}")
        self.assertIn('name="group_mode"', detail.text)
        self.assertIn('value="merged"', detail.text)
        self.assertIn("/static/activity_grouping.js", detail.text)

        imported = self.client.post(
            f"/activities/{batch_id}/import",
            data={
                "group_mode": "merged",
                "merged_product_name": "测试快闪全系列合集",
            },
            follow_redirects=False,
        )

        self.assertEqual(imported.status_code, 303)
        [product] = database.list_products()
        self.assertEqual(product["name"], "测试快闪全系列合集")
        self.assertEqual(product["stock"], 5)
        self.assertEqual(product["product_type"], "多系列周边")
        self.assertEqual(
            {sku["sku_name"] for sku in database.list_skus(product["id"])},
            {"角色 A 立牌", "角色 B 徽章"},
        )
        imported_product_ids = {
            item["imported_product_id"] for item in database.list_activity_items(batch_id)
        }
        self.assertEqual(imported_product_ids, {product["id"]})

        repeated = self.client.post(
            f"/activities/{batch_id}/import",
            data={
                "group_mode": "merged",
                "merged_product_name": "测试快闪全系列合集（第二版）",
            },
            follow_redirects=False,
        )

        self.assertEqual(repeated.status_code, 303)
        products = database.list_products()
        self.assertEqual(len(products), 2)
        product_ids = sorted(product["id"] for product in products)
        self.assertEqual(
            database.list_activity_generated_product_ids(batch_id),
            list(reversed(product_ids)),
        )
        self.assertEqual(
            {
                item["imported_product_id"]
                for item in database.list_activity_items(batch_id)
            },
            {product_ids[-1]},
        )
        refreshed_detail = self.client.get(f"/activities/{batch_id}")
        self.assertIn(f'/products/{product_ids[1]}/edit', refreshed_detail.text)
        self.assertNotIn(f'/products/{product_ids[0]}/edit', refreshed_detail.text)
        self.assertIn("最新生成", refreshed_detail.text)

    def test_merged_generation_keeps_gallery_reference_and_sku_images_separate(self) -> None:
        batch_id = database.create_activity_batch(
            name="三类图片活动",
            event_name="图片角色测试",
            group_mode="merged",
        )
        for filename, color in (
            ("gallery-a.jpg", "white"),
            ("gallery-b.jpg", "gray"),
            ("reference.jpg", "blue"),
            ("sku-a.jpg", "red"),
            ("sku-b.jpg", "green"),
        ):
            Image.new("RGB", (800, 1000), color).save(main_module.UPLOAD_DIR / filename)
        gallery_a = database.add_activity_image(
            batch_id, "/uploads/gallery-a.jpg", "gallery", "gallery-a.jpg"
        )
        gallery_b = database.add_activity_image(
            batch_id, "/uploads/gallery-b.jpg", "gallery", "gallery-b.jpg"
        )
        reference = database.add_activity_image(
            batch_id, "/uploads/reference.jpg", "reference", "reference.jpg"
        )
        sku_a = database.add_activity_image(
            batch_id, "/uploads/sku-a.jpg", "sku", "sku-a.jpg"
        )
        sku_b = database.add_activity_image(
            batch_id, "/uploads/sku-b.jpg", "sku", "sku-b.jpg"
        )
        database.replace_activity_items(
            batch_id,
            [
                {
                    "series_name": "角色周边",
                    "group_name": "全部商品",
                    "item_name": "角色 A 徽章",
                    "character_name": "角色 A",
                    "product_type": "徽章",
                    "spec_name": "商品类型",
                    "original_price": 20,
                    "suggested_price": 30,
                    "stock": 2,
                    "source_image_ids": [reference],
                    "sku_image_ids": [sku_a],
                    "evidence": "资料图标价",
                    "confidence": 0.99,
                    "needs_review": False,
                    "approved": True,
                },
                {
                    "series_name": "角色周边",
                    "group_name": "全部商品",
                    "item_name": "角色 B 立牌",
                    "character_name": "角色 B",
                    "product_type": "立牌",
                    "spec_name": "商品类型",
                    "original_price": 40,
                    "suggested_price": 50,
                    "stock": 3,
                    "source_image_ids": [reference],
                    "sku_image_ids": [sku_b],
                    "evidence": "资料图标价",
                    "confidence": 0.99,
                    "needs_review": False,
                    "approved": True,
                },
            ],
        )

        response = self.client.post(
            f"/activities/{batch_id}/import",
            data={"group_mode": "merged", "merged_product_name": "角色周边合集"},
            follow_redirects=False,
        )

        self.assertEqual(response.status_code, 303)
        [product] = database.list_products()
        self.assertEqual(
            product["image_paths"],
            ["/uploads/gallery-a.jpg", "/uploads/gallery-b.jpg"],
        )
        self.assertNotIn("/uploads/reference.jpg", product["image_paths"])
        self.assertNotIn("/uploads/sku-a.jpg", product["image_paths"])
        skus = {sku["sku_name"]: sku for sku in database.list_skus(product["id"])}
        self.assertEqual(skus["角色 A 徽章"]["price"], 30)
        self.assertEqual(skus["角色 A 徽章"]["stock"], 2)
        self.assertEqual(skus["角色 A 徽章"]["image_path"], "/uploads/sku-a.jpg")
        self.assertEqual(skus["角色 B 立牌"]["price"], 50)
        self.assertEqual(skus["角色 B 立牌"]["stock"], 3)
        self.assertEqual(skus["角色 B 立牌"]["image_path"], "/uploads/sku-b.jpg")
        self.assertEqual({gallery_a, gallery_b}, {
            image["id"]
            for image in database.list_activity_images(batch_id)
            if image["image_kind"] == "gallery"
        })

    def test_activity_sku_names_are_used_verbatim_when_publish_ready(self) -> None:
        items = [
            {
                "id": 1,
                "series_name": "很长且不应写入规格的系列名称",
                "item_name": "卡茜Q版亚克力立牌",
            },
            {
                "id": 2,
                "series_name": "另一个系列",
                "item_name": "糖糖Q版亚克力立牌",
            },
        ]
        names = main_module.build_activity_sku_names(items)

        self.assertEqual(
            names,
            {1: "卡茜Q版亚克力立牌", 2: "糖糖Q版亚克力立牌"},
        )
        self.assertEqual(main_module.activity_sku_name_issues(items), {})

    def test_duplicate_or_long_activity_sku_names_require_manual_review(self) -> None:
        issues = main_module.activity_sku_name_issues(
            [
                {
                    "id": 1,
                    "series_name": "系列一",
                    "item_name": "超天酱限定Q版亚克力流沙立牌豪华版",
                },
                {
                    "id": 2,
                    "series_name": "系列二",
                    "item_name": "卡茜Q版亚克力立牌",
                },
                {
                    "id": 3,
                    "series_name": "系列三",
                    "item_name": "卡茜Q版亚克力立牌",
                },
            ]
        )

        self.assertIn("超过 12 个字符", issues[1])
        self.assertIn("重复", issues[2])
        self.assertIn("重复", issues[3])

    def test_more_than_nine_actual_photos_can_be_uploaded_for_final_selection(self) -> None:
        batch_id = database.create_activity_batch(name="九图上限")
        for index in range(9):
            database.add_activity_image(
                batch_id,
                f"/uploads/existing-{index}.jpg",
                "product",
                f"existing-{index}.jpg",
            )

        response = self.client.post(
            f"/activities/{batch_id}/images",
            files=[
                ("product_images", ("tenth.jpg", b"actual", "image/jpeg")),
                ("reference_images", ("reference.jpg", b"reference", "image/jpeg")),
            ],
            follow_redirects=False,
        )

        self.assertEqual(response.status_code, 303)
        images = database.list_activity_images(batch_id)
        self.assertEqual(len(images), 11)
        self.assertEqual(sum(image["image_kind"] in {"product", "gallery"} for image in images), 10)

    def test_selected_skus_can_be_bulk_updated_without_changing_others(self) -> None:
        product_id = database.create_product(
            name="批量库存测试",
            price=20,
            stock=3,
            description="测试",
            image_paths=[],
        )
        first_id = database.create_sku(product_id, "款式一", 20, 1)
        second_id = database.create_sku(product_id, "款式二", 20, 2)
        third_id = database.create_sku(product_id, "款式三", 20, 3)

        page = self.client.get(f"/products/{product_id}/edit")
        self.assertIn('class="sku-batch-select"', page.text)
        self.assertIn("应用并保存已选 SKU", page.text)

        response = self.client.post(
            f"/products/{product_id}/skus-bulk-update",
            data={"sku_ids": f"{first_id},{third_id}", "sku_price": "", "sku_stock": "9"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["updated"], 2)
        self.assertEqual(database.get_sku(product_id, first_id)["stock"], 9)
        self.assertEqual(database.get_sku(product_id, second_id)["stock"], 2)
        self.assertEqual(database.get_sku(product_id, third_id)["stock"], 9)

    def test_publish_preview_can_create_one_job_per_selected_account(self) -> None:
        Image.new("RGB", (800, 1000), "white").save(main_module.UPLOAD_DIR / "actual.jpg")
        product_id = database.create_product(
            name="多账号同步商品",
            price=20,
            stock=3,
            description="测试商品描述",
            image_paths=["/uploads/actual.jpg"],
            category="其他闲置",
        )
        account_a = database.create_xianyu_account("发布账号 A", "target")
        account_b = database.create_xianyu_account("发布账号 B", "target")

        with (
            patch.object(main_module, "build_publish_draft", return_value={"can_publish": True, "errors": []}),
            patch.object(main_module, "launch_xianyu_worker", return_value="started") as launch,
        ):
            response = self.client.post(
                f"/products/{product_id}/open-xianyu",
                data={"target_account_ids": [str(account_a), str(account_b)]},
                follow_redirects=False,
            )

        self.assertEqual(response.status_code, 303)
        jobs = database.list_publish_jobs(product_id)
        self.assertEqual({job["target_account_id"] for job in jobs}, {account_a, account_b})
        self.assertEqual(launch.call_count, 2)

    def test_activity_upload_page_exposes_separate_clipboard_paste_zones(self) -> None:
        batch_id = database.create_activity_batch(name="剪贴板上传")

        response = self.client.get(f"/activities/{batch_id}")

        self.assertEqual(response.status_code, 200)
        self.assertIn('data-paste-target="activity-product-images"', response.text)
        self.assertIn('data-paste-target="activity-reference-images"', response.text)
        self.assertIn('data-paste-target="activity-sku-images"', response.text)
        self.assertIn("点击这里，然后按 Ctrl+V 粘贴图片", response.text)
        self.assertIn("/static/activity_clipboard.js", response.text)
        self.assertIn("bootstrap@5.3.8", response.text)
        self.assertIn('class="row g-3"', response.text)

    def test_chatgpt_package_and_manual_result_import_avoid_api_call(self) -> None:
        batch_id = database.create_activity_batch(name="ChatGPT 手动识图", event_name="测试活动")
        Image.new("RGB", (800, 1000), "white").save(main_module.UPLOAD_DIR / "actual.jpg")
        image_id = database.add_activity_image(
            batch_id,
            "/uploads/actual.jpg",
            "product",
            "actual.jpg",
        )

        package = self.client.get(f"/activities/{batch_id}/chatgpt-package")
        self.assertEqual(package.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(package.content)) as archive:
            names = archive.namelist()
            self.assertIn("ChatGPT识图提示词.txt", names)
            self.assertTrue(any(name.startswith(f"images/I{image_id}_product_") for name in names))

        payload = {
            "items": [
                {
                    "series_name": "测试系列",
                    "item_name": "角色款",
                    "character_name": "角色",
                    "product_type": "徽章",
                    "spec_name": "商品类型",
                    "original_price": 22,
                    "stock": 1,
                    "component_count": 1,
                    "source_image_ids": [f"I{image_id}"],
                    "evidence": "实拍与价目对应",
                    "confidence": 0.95,
                    "needs_review": False,
                }
            ]
        }
        imported = self.client.post(
            f"/activities/{batch_id}/chatgpt-import",
            data={"chatgpt_result": json.dumps(payload, ensure_ascii=False)},
            follow_redirects=False,
        )

        self.assertEqual(imported.status_code, 303)
        [item] = database.list_activity_items(batch_id)
        self.assertEqual(item["suggested_price"], 32)
        self.assertEqual(item["source_image_ids"], [image_id])

    def test_chatgpt_package_splits_more_than_twenty_images_into_ordered_batches(self) -> None:
        batch_id = database.create_activity_batch(name="ChatGPT 分批识图", event_name="测试活动")
        image_ids = []
        for number in range(21):
            filename = f"batch-image-{number}.jpg"
            Image.new("RGB", (20, 20), "white").save(main_module.UPLOAD_DIR / filename)
            image_ids.append(
                database.add_activity_image(
                    batch_id,
                    f"/uploads/{filename}",
                    "product" if number == 0 else "reference",
                    filename,
                )
            )

        response = self.client.get(f"/activities/{batch_id}")
        self.assertEqual(response.status_code, 200)
        self.assertIn("已按每批最多 20 张分成 2 个批次", response.text)
        self.assertIn("复制第 1 批提示词", response.text)
        self.assertIn("复制第 2 批提示词", response.text)

        package = self.client.get(f"/activities/{batch_id}/chatgpt-package")
        self.assertEqual(package.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(package.content)) as archive:
            names = archive.namelist()
            first_batch = [name for name in names if name.startswith("批次01/images/")]
            second_batch = [name for name in names if name.startswith("批次02/images/")]
            self.assertEqual(len(first_batch), 20)
            self.assertEqual(len(second_batch), 1)
            self.assertIn("批次01/提示词.txt", names)
            self.assertIn("批次02/提示词.txt", names)
            final_prompt = archive.read("批次02/提示词.txt").decode("utf-8")
            self.assertIn(f"图片 I{image_ids[0]}", final_prompt)
            self.assertIn(f"图片 I{image_ids[-1]}", final_prompt)

    def test_existing_drafts_can_complete_ambiguous_item_names_without_reanalysis(self) -> None:
        batch_id = database.create_activity_batch(name="补全名称")
        database.replace_activity_items(
            batch_id,
            [
                {
                    "series_name": "快闪系列",
                    "item_name": "糖糖款",
                    "character_name": "糖糖",
                    "product_type": "亚克力流麻",
                    "spec_name": "角色",
                    "original_price": 88,
                    "suggested_price": 98,
                    "stock": 1,
                    "component_count": 1,
                    "source_image_ids": [],
                    "evidence": "测试",
                    "confidence": 0.99,
                    "needs_review": False,
                    "approved": True,
                }
            ],
        )

        response = self.client.post(
            f"/activities/{batch_id}/complete-item-names",
            follow_redirects=False,
        )

        self.assertEqual(response.status_code, 303)
        [item] = database.list_activity_items(batch_id)
        self.assertEqual(item["item_name"], "糖糖亚克力流麻")
        self.assertEqual(item["spec_name"], "商品类型")
        self.assertTrue(item["approved"])

    def test_saving_item_redirects_back_to_same_card(self) -> None:
        batch_id = database.create_activity_batch(name="保存定位")
        item_id = database.create_activity_item(batch_id, "测试系列", "角色徽章", 30)

        response = self.client.post(
            f"/activities/{batch_id}/items/{item_id}",
            data={
                "series_name": "测试系列",
                "item_name": "角色徽章",
                "character_name": "角色",
                "product_type": "徽章",
                "spec_name": "商品类型",
                "original_price": "20",
                "suggested_price": "30",
                "stock": "1",
                "component_count": "1",
                "evidence": "测试",
                "approved": "1",
            },
            follow_redirects=False,
        )

        self.assertEqual(response.status_code, 303)
        self.assertTrue(response.headers["location"].endswith(f"#activity-item-{item_id}"))

        async_response = self.client.post(
            f"/activities/{batch_id}/items/{item_id}",
            data={
                "series_name": "测试系列",
                "item_name": "角色亚克力",
                "character_name": "角色",
                "product_type": "亚克力",
                "spec_name": "商品类型",
                "original_price": "20",
                "suggested_price": "30",
                "stock": "1",
                "component_count": "1",
                "evidence": "异步保存测试",
                "approved": "1",
            },
            headers={
                "Accept": "application/json",
                "X-Requested-With": "XMLHttpRequest",
            },
            follow_redirects=False,
        )
        self.assertEqual(async_response.status_code, 200)
        self.assertEqual(
            async_response.json(),
            {
                "ok": True,
                "message": f"商品草稿 #{item_id} 已保存",
                "item_id": item_id,
                "item_name": "角色亚克力",
            },
        )
        detail = self.client.get(f"/activities/{batch_id}")
        self.assertIn("data-activity-bulk-form", detail.text)
        self.assertIn("/static/activity_item_save.js", detail.text)


if __name__ == "__main__":
    unittest.main()
