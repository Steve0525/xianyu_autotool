from __future__ import annotations

import unittest
from unittest.mock import patch

import app.xianyu_automation as automation
from app.xianyu_automation import (
    PublishFormLostError,
    launch_persistent_publish_context,
    replace_publish_page,
    report_publish_verification,
    require_publish_form,
    verify_filled_product,
)


class FakePublishPage:
    def evaluate(self, script: str) -> dict:
        # A stray token after the JavaScript expression (the regression fixed
        # here was `r`) would make Playwright raise ReferenceError.
        assert script.strip().endswith("})"), script
        return {
            "bodyText": "测试商品 测试文案",
            "inputValues": ["99", "10"],
            "uploadedFiles": 1,
            "itemImageCount": 1,
        }


class XianyuPublishVerificationTests(unittest.TestCase):
    def test_queue_switch_uses_fresh_page_and_closes_previous_form(self) -> None:
        class PreviousPage:
            closed = False

            def close(self) -> None:
                self.closed = True

        class Context:
            fresh_page = object()

            def new_page(self):
                return self.fresh_page

        context = Context()
        previous = PreviousPage()

        result = replace_publish_page(context, previous)

        self.assertIs(result, context.fresh_page)
        self.assertTrue(previous.closed)

    def test_failed_verification_is_returned_so_batch_can_skip_item(self) -> None:
        product = {"id": 39}
        callbacks: list[tuple[str, dict]] = []
        failed = {"ok": False, "errors": ["规格填写校验失败"]}

        with patch.object(automation, "verify_filled_product", return_value=failed):
            result = report_publish_verification(
                object(),
                product,
                lambda _product, status, verification: callbacks.append((status, verification)),
            )

        self.assertIs(result, failed)
        self.assertEqual(callbacks, [("failed", failed)])

    def test_browser_launch_retries_when_profile_was_just_released(self) -> None:
        class Chromium:
            calls = 0

            def launch_persistent_context(self, **kwargs):
                self.calls += 1
                if self.calls < 3:
                    raise RuntimeError("Target page, context or browser has been closed")
                return "context"

        chromium = Chromium()
        playwright = type("Playwright", (), {"chromium": chromium})()
        sleeps: list[int] = []

        result = launch_persistent_publish_context(
            playwright,
            automation.PROFILE_DIR,
            sleep_fn=sleeps.append,
        )

        self.assertEqual(result, "context")
        self.assertEqual(chromium.calls, 3)
        self.assertEqual(sleeps, [2, 3])

    def test_browser_launch_reports_profile_contention_after_retries(self) -> None:
        class Chromium:
            def launch_persistent_context(self, **kwargs):
                raise RuntimeError("Target page, context or browser has been closed")

        playwright = type("Playwright", (), {"chromium": Chromium()})()

        with self.assertRaisesRegex(RuntimeError, "浏览器目录仍被占用"):
            launch_persistent_publish_context(
                playwright,
                automation.PROFILE_DIR,
                attempts=2,
                sleep_fn=lambda _: None,
            )

    def test_verification_script_has_no_trailing_javascript_token(self) -> None:
        product = {
            "manual_title": "测试商品",
            "manual_description": "测试文案",
            "_fill_result": {
                "login": True,
                "title": True,
                "description": True,
                "price": True,
                "images": True,
                "sku_specs": True,
            },
            "publish_draft": {
                "description": "测试商品\n\n测试文案",
                "images": [{"path": "/uploads/test.jpg"}],
                "sku_items": [{"name": "单规格", "price": 99, "stock": 10}],
            },
        }

        with patch.object(
            automation,
            "read_publish_description",
            return_value="测试商品\n\n测试文案",
        ):
            result = verify_filled_product(FakePublishPage(), product)

        self.assertTrue(result["ok"])
        self.assertEqual(result["errors"], [])

    def test_missing_description_line_breaks_blocks_manual_review(self) -> None:
        product = {
            "manual_title": "测试商品",
            "manual_description": "第一行\n第二行",
            "_fill_result": {
                "login": True,
                "title": True,
                "description": True,
                "price": True,
                "images": True,
                "sku_specs": True,
                "category": True,
                "page_stable": True,
            },
            "publish_draft": {
                "description": "测试商品\n第一行\n第二行",
                "images": [],
                "sku_items": [{"name": "单规格", "price": 99, "stock": 10}],
            },
        }

        with patch.object(
            automation,
            "read_publish_description",
            return_value="测试商品 第一行 第二行",
        ):
            result = verify_filled_product(FakePublishPage(), product)

        self.assertFalse(result["ok"])
        self.assertIn("文案换行回填校验失败", result["errors"])

    def test_fatal_fill_error_skips_page_evaluation(self) -> None:
        class PageThatMustNotBeEvaluated:
            def evaluate(self, script: str) -> dict:
                raise AssertionError("verification must stop before evaluating a lost form")

        product = {
            "_fill_result": {
                "login": True,
                "page_stable": False,
                "fatal_error": "闲鱼发布页面在填写规格时变为空白，已停止自动填写",
            }
        }

        result = verify_filled_product(PageThatMustNotBeEvaluated(), product)

        self.assertFalse(result["ok"])
        self.assertIn("变为空白", result["errors"][0])

    def test_missing_publish_form_stops_sku_work(self) -> None:
        class Page:
            def wait_for_timeout(self, milliseconds: int) -> None:
                return None

        with (
            patch.object(automation, "is_publish_form_visible", return_value=False),
            patch.object(automation, "count_editables", return_value=0),
        ):
            with self.assertRaises(PublishFormLostError):
                require_publish_form(Page(), "测试步骤")

    def test_spec_value_placeholder_rejects_custom_type_input(self) -> None:
        self.assertFalse(automation.is_sku_value_placeholder("请输入具体的规格类型", "商品"))
        self.assertFalse(automation.is_sku_value_placeholder("请选择规格类型", "商品"))
        self.assertTrue(automation.is_sku_value_placeholder("请输入具体的商品", "商品"))
        self.assertTrue(automation.is_sku_value_placeholder("请输入规格值", "商品"))

    def test_category_is_rechecked_after_xianyu_auto_classification(self) -> None:
        class Page:
            def __init__(self) -> None:
                self.waits: list[int] = []

            def wait_for_timeout(self, milliseconds: int) -> None:
                self.waits.append(milliseconds)

        page = Page()
        states = [
            {"selected": "游戏动漫徽章", "hasControl": True},
            {"selected": "其他闲置", "hasControl": True},
        ]
        with (
            patch.object(automation, "read_publish_category", side_effect=states),
            patch.object(automation, "select_publish_category", return_value=True) as select,
        ):
            result = automation.stabilize_publish_category(
                page,
                "其他闲置",
                recommendation_wait_ms=10,
                verification_wait_ms=20,
            )

        self.assertTrue(result)
        select.assert_called_once_with(page, "其他闲置")
        self.assertEqual(page.waits, [10, 20])

    def test_wrong_final_category_blocks_manual_review(self) -> None:
        product = {
            "manual_title": "测试商品",
            "manual_description": "测试文案",
            "_fill_result": {
                "login": True,
                "title": True,
                "description": True,
                "price": True,
                "images": True,
                "sku_specs": True,
                "category": False,
                "page_stable": True,
            },
            "publish_draft": {
                "description": "测试商品\n\n测试文案",
                "images": [{"path": "/uploads/test.jpg"}],
                "sku_items": [{"name": "单规格", "price": 99, "stock": 10}],
            },
        }

        with patch.object(
            automation,
            "read_publish_description",
            return_value="测试商品\n\n测试文案",
        ):
            result = verify_filled_product(FakePublishPage(), product)

        self.assertFalse(result["ok"])
        self.assertIn("分类回填校验失败", result["errors"][0])

    def test_other_category_scrolls_to_verified_last_option(self) -> None:
        class Frame:
            def evaluate(self, script: str, args: dict | None = None) -> dict:
                if script == automation.CATEGORY_SCROLL_BOTTOM_SCRIPT:
                    return {"scrolled": True, "after": 300, "scrollHeight": 600, "clientHeight": 300}
                if script == automation.CATEGORY_LAST_OPTION_CLICK_SCRIPT:
                    self.assert_category(args)
                    return {"clicked": True, "text": "其他闲置", "optionCount": 10}
                return {}

            @staticmethod
            def assert_category(args: dict | None) -> None:
                if args != {"categoryName": "其他闲置"}:
                    raise AssertionError(args)

        class Page:
            frames = [Frame()]

            def wait_for_timeout(self, milliseconds: int) -> None:
                self.waited = milliseconds

        page = Page()
        self.assertTrue(automation.click_last_category_option(page, "其他闲置"))
        self.assertEqual(page.waited, 700)

    def test_other_category_uses_fixed_default_when_control_is_absent(self) -> None:
        class Frame:
            def evaluate(self, script: str, args: dict | None = None) -> dict:
                if script == automation.CATEGORY_CURRENT_SCRIPT:
                    return {"selected": "", "hasControl": False}
                return {"ok": False, "reason": "category trigger not found"}

        class Page:
            frames = [Frame()]

            def evaluate(self, script: str, args: dict | None = None):
                return None

            def wait_for_timeout(self, milliseconds: int) -> None:
                return None

        with patch.object(automation, "is_publish_form_visible", return_value=True):
            self.assertTrue(automation.select_publish_category(Page(), "其他闲置"))


if __name__ == "__main__":
    unittest.main()
