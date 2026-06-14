from __future__ import annotations

import os
from pathlib import Path
from typing import Any


BASE_DIR = Path(__file__).resolve().parent.parent
PROFILE_DIR = BASE_DIR / "browser-profile"
DEFAULT_PUBLISH_URL = "https://seller.goofish.com/?site=COMMONPRO#/seller-item/publish"


TEXT = {
    "publish": ["\u53d1\u5e03", "\u5356\u95f2\u7f6e", "\u53d1\u95f2\u7f6e", "\u53d1\u5e03\u95f2\u7f6e", "\u6211\u8981\u5356"],
    "title": ["title", "name", "\u6807\u9898", "\u5546\u54c1", "\u5b9d\u8d1d", "\u7269\u54c1"],
    "price": ["price", "amount", "\u4ef7\u683c", "\u552e\u4ef7", "\u51fa\u4ef7", "\u5143"],
    "description": ["desc", "description", "detail", "\u63cf\u8ff0", "\u4ecb\u7ecd", "\u8be6\u60c5", "\u6587\u6848"],
}

GOOFISH_FORM_MARKERS = ["\u5b9d\u8d1d\u63cf\u8ff0", "\u5b9d\u8d1d\u56fe\u7247", "\u5546\u54c1\u89c4\u683c", "\u4ef7\u683c"]
LOGIN_PAGE_MARKERS = ["手机扫码安全登录", "快速进入", "其他账号登录", "闲鱼APP扫码"]


FIELD_CANDIDATES = {
    "title": [
        "input[name*='title' i]",
        "input[name*='name' i]",
        "input[placeholder*='\u6807\u9898']",
        "input[placeholder*='\u5546\u54c1']",
        "input[placeholder*='\u5b9d\u8d1d']",
        "textarea[placeholder*='\u6807\u9898']",
        "[contenteditable='true'][aria-label*='\u6807\u9898']",
    ],
    "price": [
        "input[name*='price' i]",
        "input[placeholder*='\u4ef7\u683c']",
        "input[placeholder*='\u552e\u4ef7']",
        "input[type='number']",
    ],
    "description": [
        "textarea[name*='desc' i]",
        "textarea[placeholder*='\u63cf\u8ff0']",
        "textarea[placeholder*='\u4ecb\u7ecd']",
        "textarea[placeholder*='\u8be6\u60c5']",
        "[contenteditable='true'][aria-label*='\u63cf\u8ff0']",
    ],
}


def open_xianyu_publish(product: dict[str, Any]) -> None:
    run_xianyu_publish_loop(product, lambda: None)


def run_xianyu_publish_loop(product: dict[str, Any], next_product_loader: Any) -> None:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    publish_url = get_publish_url()
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright:
        try:
            context = playwright.chromium.launch_persistent_context(
                user_data_dir=str(PROFILE_DIR),
                headless=False,
                no_viewport=True,
                slow_mo=80,
                args=[
                    "--start-maximized",
                    "--window-size=1920,1200",
                    "--disable-blink-features=AutomationControlled",
                ],
            )
        except PlaywrightError as exc:
            raise RuntimeError(
                "Playwright browser failed to start. Run: python -m playwright install chromium"
            ) from exc

        page = context.pages[0] if context.pages else context.new_page()
        page = fill_product_in_context(context, page, product, publish_url)
        while True:
            try:
                page.wait_for_timeout(1000)
                next_product = next_product_loader()
                if next_product:
                    print(f"received next product task: {next_product.get('id')}", flush=True)
                    page = fill_product_in_context(context, page, next_product, publish_url)
            except Exception:
                return


def get_publish_url() -> str:
    return (
        os.getenv("XIANYU_PUBLISH_URL")
        or os.getenv("XIANUY_PUBLISH_URL")
        or DEFAULT_PUBLISH_URL
    )


def build_image_files(product: dict[str, Any]) -> list[str]:
    return [
        str((BASE_DIR / path.lstrip("/")).resolve())
        for path in product.get("image_paths", [])
        if (BASE_DIR / path.lstrip("/")).exists()
    ]


def build_sku_image_files(product: dict[str, Any]) -> list[str]:
    paths = []
    fallback = next(iter(product.get("image_paths", []) or []), "")
    for sku in product.get("skus") or []:
        path = str(sku.get("image_path") or fallback or "").strip()
        if not path:
            paths.append("")
            continue
        resolved = BASE_DIR / path.lstrip("/")
        paths.append(str(resolved.resolve()) if resolved.exists() else "")
    return paths


def fill_product_in_context(context: Any, page: Any, product: dict[str, Any], publish_url: str) -> Any:
    image_files = build_image_files(product)
    page.goto(publish_url, wait_until="domcontentloaded")
    page.wait_for_timeout(2500)
    if not pass_login_gate_if_needed(page, publish_url):
        print("login gate still active; skip fill until login is completed", flush=True)
        dump_editable_debug(page)
        return page

    print(f"opened url: {page.url}", flush=True)
    if is_publish_page(page.url):
        print("publish page opened directly; skip publish entry click", flush=True)
    else:
        page = maybe_open_publish_entry(context, page)
    print(f"active page url after publish entry: {page.url}", flush=True)
    wait_for_publish_form(page)
    category_ok = select_publish_category(page, "其他闲置")
    print(f"category selected: {category_ok}", flush=True)

    specific = fill_goofish_publish_form(page, product, image_files)
    if specific.get("matched"):
        title_ok = specific["title"]
        price_ok = specific["price"]
        desc_ok = specific["description"]
        image_ok = specific["images"]
        sku_ok = specific["sku_specs"]
    else:
        multi_sku = len([sku for sku in product.get("skus", []) if str(sku.get("sku_name") or "").strip()]) > 1
        title_ok = fill_field(page, "title", build_title(product))
        price_ok = False if multi_sku else fill_field(page, "price", str(product["price"]))
        desc_ok = fill_field(page, "description", build_description(product))
        image_ok = upload_images(page, image_files)
        sku_ok = fill_sku_specs(page, product)
        price_ok = price_ok or sku_ok

    print(
        f"fill result: title={title_ok}, price={price_ok}, description={desc_ok}, images={image_ok}, sku_specs={sku_ok}",
        flush=True,
    )
    dump_editable_debug(page)
    return page


def pass_login_gate_if_needed(page: Any, publish_url: str) -> bool:
    for attempt in range(120):
        if is_publish_form_visible(page):
            return True
        if not is_login_page(page):
            return True

        if attempt == 0:
            print("login gate detected; trying quick enter or waiting for scan login", flush=True)
        if click_quick_enter(page):
            page.wait_for_timeout(2500)
            try:
                if not is_publish_page(page.url):
                    page.goto(publish_url, wait_until="domcontentloaded")
            except Exception as exc:
                print(f"publish navigation after quick enter skipped: {type(exc).__name__}: {exc}", flush=True)
            page.wait_for_timeout(2000)
            continue

        page.wait_for_timeout(1000)
    return is_publish_form_visible(page)


def is_login_page(page: Any) -> bool:
    try:
        body_text = page.locator("body").inner_text(timeout=500)
    except Exception:
        return "login" in page.url
    return "login" in page.url or any(marker in body_text for marker in LOGIN_PAGE_MARKERS)


def is_publish_form_visible(page: Any) -> bool:
    try:
        body_text = page.locator("body").inner_text(timeout=500)
        return any(marker in body_text for marker in GOOFISH_FORM_MARKERS)
    except Exception:
        return False


def click_quick_enter(page: Any) -> bool:
    for text in ["快速进入", "进入工作台", "进入"]:
        try:
            locator = page.get_by_text(text, exact=True).first
            if locator.count() and locator.is_visible(timeout=500):
                locator.click(timeout=1500)
                print(f"clicked login quick entry: {text}", flush=True)
                return True
        except Exception as exc:
            print(f"quick entry click skipped: {type(exc).__name__}: {exc}", flush=True)

    for frame in page.frames:
        try:
            result = frame.evaluate(QUICK_ENTER_CLICK_SCRIPT)
            if result and result.get("clicked"):
                print(f"clicked login quick entry by script: {result}", flush=True)
                return True
        except Exception as exc:
            print(f"quick entry script skipped: {type(exc).__name__}: {exc}", flush=True)
    return False


def maybe_open_publish_entry(context: Any, page: Any) -> Any:
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

    for text in TEXT["publish"]:
        try:
            locator = page.get_by_text(text, exact=False).first
            if locator.count():
                print(f"clicked publish entry by text: {text}", flush=True)
                before_pages = list(context.pages)
                try:
                    with page.expect_popup(timeout=3000) as popup_info:
                        locator.click(timeout=1500)
                    new_page = popup_info.value
                    new_page.wait_for_load_state("domcontentloaded", timeout=10000)
                    new_page.bring_to_front()
                    return new_page
                except PlaywrightTimeoutError:
                    page.wait_for_timeout(1500)
                    new_pages = [candidate for candidate in context.pages if candidate not in before_pages]
                    if new_pages:
                        new_page = new_pages[-1]
                        new_page.wait_for_load_state("domcontentloaded", timeout=10000)
                        new_page.bring_to_front()
                        return new_page
                    latest_page = context.pages[-1] if context.pages else page
                    latest_page.bring_to_front()
                    return latest_page
                except Exception as exc:
                    print(f"popup capture skipped: {type(exc).__name__}: {exc}", flush=True)
                    page.wait_for_timeout(1500)
                    latest_page = context.pages[-1] if context.pages else page
                    latest_page.bring_to_front()
                    return latest_page
        except PlaywrightTimeoutError:
            continue
        except Exception as exc:
            print(f"publish entry click skipped: {type(exc).__name__}: {exc}", flush=True)
    return page


def is_publish_page(url: str) -> bool:
    return "seller-item/publish" in url or "/publish" in url


def wait_for_editable_area(page: Any) -> None:
    for _ in range(12):
        if count_editables(page) > 0:
            return
        page.wait_for_timeout(500)


def wait_for_publish_form(page: Any) -> None:
    for _ in range(60):
        if is_publish_form_visible(page):
            print("publish form detected by page text", flush=True)
            return
        if count_editables(page) > 2:
            print("publish form guessed by editable count", flush=True)
            return
        page.wait_for_timeout(500)
    print("publish form wait timed out; continuing with fallback fill", flush=True)


def build_description(product: dict[str, Any]) -> str:
    title = build_title(product)
    description = str(
        product.get("manual_description")
        or product.get("description")
        or product.get("name")
        or ""
    ).strip()
    if title and description and not description.startswith(title):
        return f"{title}\n\n{description}"
    return description


def build_title(product: dict[str, Any]) -> str:
    return str(
        product.get("manual_title")
        or product.get("xianyu_title")
        or product.get("name")
        or ""
    ).strip()


def fill_goofish_publish_form(page: Any, product: dict[str, Any], image_files: list[str]) -> dict[str, bool]:
    result = None
    multi_sku = len([sku for sku in product.get("skus", []) if str(sku.get("sku_name") or "").strip()]) > 1
    args = {
        "name": build_title(product),
        "description": build_description(product),
        "price": str(product.get("price") or ""),
        "skipSinglePrice": multi_sku,
    }
    force_publish_form = is_publish_page(page.url)
    for frame in page.frames:
        try:
            result = frame.evaluate(GOOFISH_SPECIFIC_FILL_SCRIPT, args)
            if result and result.get("matched"):
                break
        except Exception as exc:
            print(f"goofish specific fill skipped: {type(exc).__name__}: {exc}", flush=True)
    if not result:
        result = {"matched": force_publish_form, "title": False, "price": False, "description": False}
    if force_publish_form:
        result["matched"] = True
    if not result.get("matched"):
        return {"matched": False, "title": False, "price": False, "description": False, "images": False, "sku_specs": False}

    if not result.get("description"):
        result["description"] = fill_description_for_publish_page(page, args["description"])
    if not multi_sku and not result.get("price"):
        result["price"] = fill_price_for_publish_page(page, args["price"])

    image_ok = upload_images(page, image_files)
    sku_ok = fill_sku_specs(page, product)
    print(f"goofish specific fill result: {result}, images={image_ok}, sku_specs={sku_ok}", flush=True)
    return {
        "matched": True,
        "title": bool(result.get("title")),
        "price": bool(result.get("price")) or sku_ok,
        "description": bool(result.get("description")),
        "images": image_ok,
        "sku_specs": sku_ok,
    }


def select_publish_category(page: Any, category_name: str = "其他闲置") -> bool:
    for frame in page.frames:
        try:
            current = frame.evaluate(CATEGORY_CURRENT_SCRIPT)
            if current and current.get("selected") == category_name:
                return True
        except Exception:
            pass

    for attempt in range(3):
        try:
            point = page.evaluate(CATEGORY_TRIGGER_POINT_SCRIPT)
            if not point:
                continue
            page.mouse.click(point["x"], point["y"])
            page.wait_for_timeout(500)
            if click_category_option(page, category_name):
                page.wait_for_timeout(900)
                print(f"category selected by ui: {category_name}", flush=True)
                return True
        except Exception as exc:
            print(f"category select attempt skipped: {type(exc).__name__}: {exc}", flush=True)
        page.wait_for_timeout(400)

    for frame in page.frames:
        try:
            result = frame.evaluate(CATEGORY_SELECT_SCRIPT, {"categoryName": category_name})
            if result and result.get("ok"):
                print(f"category selected by script: {result}", flush=True)
                page.wait_for_timeout(900)
                return True
            print(f"category script not selected: {result}", flush=True)
        except Exception as exc:
            print(f"category script skipped: {type(exc).__name__}: {exc}", flush=True)
    return False


def click_category_option(page: Any, category_name: str) -> bool:
    for text in [category_name, "其他闲置", "其他"]:
        try:
            locator = page.get_by_text(text, exact=True).last
            if locator.count() and locator.is_visible(timeout=800):
                locator.click(timeout=1500)
                return True
        except Exception as exc:
            print(f"category option text click skipped: {type(exc).__name__}: {exc}", flush=True)

    for frame in page.frames:
        try:
            result = frame.evaluate(CATEGORY_OPTION_CLICK_SCRIPT, {"categoryName": category_name})
            if result and result.get("clicked"):
                print(f"category option clicked by script: {result}", flush=True)
                return True
        except Exception as exc:
            print(f"category option script skipped: {type(exc).__name__}: {exc}", flush=True)
    return False


def fill_description_for_publish_page(page: Any, value: str) -> bool:
    if fill_contenteditable_fallback(page, value):
        return True
    return fill_by_dom_index(page, value, "description")


def fill_price_for_publish_page(page: Any, value: str) -> bool:
    if fill_price_placeholder_fallback(page, value):
        return True
    return fill_by_dom_index(page, value, "price")


def fill_contenteditable_fallback(page: Any, value: str) -> bool:
    selectors = [
        "[contenteditable='true']",
        "[role='textbox']",
        "div[contenteditable]",
    ]
    for frame in page.frames:
        for selector in selectors:
            try:
                locator = frame.locator(selector).first
                if not locator.count() or not locator.is_visible(timeout=500):
                    continue
                if set_locator_value(locator, value):
                    print(f"description filled by contenteditable fallback: {selector}", flush=True)
                    return True
            except Exception as exc:
                print(f"description fallback skipped: {type(exc).__name__}: {exc}", flush=True)
    return False


def fill_price_placeholder_fallback(page: Any, value: str) -> bool:
    selectors = [
        "input[placeholder='0.00']",
        "input[type='text']",
        "input:not([type='radio']):not([type='hidden'])",
    ]
    for frame in page.frames:
        for selector in selectors:
            try:
                locator = frame.locator(selector).first
                if not locator.count() or not locator.is_visible(timeout=500):
                    continue
                if set_locator_value(locator, value):
                    print(f"price filled by placeholder fallback: {selector}", flush=True)
                    return True
            except Exception as exc:
                print(f"price fallback skipped: {type(exc).__name__}: {exc}", flush=True)
    return False


def fill_by_dom_index(page: Any, value: str, field: str) -> bool:
    args = {"value": value, "field": field}
    for frame in page.frames:
        try:
            result = frame.evaluate(DOM_INDEX_FILL_SCRIPT, args)
            if result and result.get("ok"):
                print(f"{field} filled by dom index fallback: {result}", flush=True)
                return True
        except Exception as exc:
            print(f"{field} dom index fallback skipped: {type(exc).__name__}: {exc}", flush=True)
    return False


def count_editables(page: Any) -> int:
    total = 0
    for frame in page.frames:
        try:
            total += frame.locator("input, textarea, [contenteditable='true'], [role='textbox']").count()
        except Exception:
            continue
    return total


def fill_field(page: Any, field: str, value: str) -> bool:
    if not value:
        return False

    if fill_by_selectors(page, value, FIELD_CANDIDATES[field], field):
        return True

    if fill_by_semantic_scan(page, field, value):
        return True

    if field == "description":
        return fill_by_order(page, value, prefer_textarea=True, used_order=2)
    if field == "price":
        return fill_by_order(page, value, prefer_number=True, used_order=1)
    return fill_by_order(page, value, prefer_text=True, used_order=0)


def fill_by_selectors(page: Any, value: str, selectors: list[str], field: str) -> bool:
    for frame in page.frames:
        for selector in selectors:
            try:
                locator = frame.locator(selector).first
                if not locator.count() or not locator.is_visible(timeout=300):
                    continue
                if set_locator_value(locator, value):
                    print(f"{field} filled by selector: {selector}", flush=True)
                    return True
            except Exception:
                continue
    return False


def fill_by_semantic_scan(page: Any, field: str, value: str) -> bool:
    args = {
        "field": field,
        "value": value,
        "keywords": TEXT[field],
    }
    for frame in page.frames:
        try:
            result = frame.evaluate(SEMANTIC_FILL_SCRIPT, args)
            if result and result.get("ok"):
                print(f"{field} filled by semantic scan: {result}", flush=True)
                return True
        except Exception as exc:
            print(f"{field} semantic scan skipped: {type(exc).__name__}: {exc}", flush=True)
    return False


def fill_by_order(
    page: Any,
    value: str,
    prefer_text: bool = False,
    prefer_number: bool = False,
    prefer_textarea: bool = False,
    used_order: int = 0,
) -> bool:
    args = {
        "value": value,
        "preferText": prefer_text,
        "preferNumber": prefer_number,
        "preferTextarea": prefer_textarea,
        "usedOrder": used_order,
    }
    for frame in page.frames:
        try:
            result = frame.evaluate(ORDER_FILL_SCRIPT, args)
            if result and result.get("ok"):
                print(f"filled by order fallback: {result}", flush=True)
                return True
        except Exception:
            continue
    return False


def set_locator_value(locator: Any, value: str) -> bool:
    try:
        locator.click(timeout=1000)
        locator.fill(value, timeout=1000)
        return True
    except Exception:
        pass

    try:
        locator.click(timeout=1000)
        locator.press("Control+A", timeout=500)
        locator.type(value, timeout=2000)
        return True
    except Exception:
        return False


def upload_images(page: Any, image_files: list[str]) -> bool:
    if not image_files:
        return False

    for frame in page.frames:
        try:
            inputs = frame.locator("input[type='file']")
            if not inputs.count():
                continue
            inputs.first.set_input_files(image_files, timeout=3000)
            print(f"images uploaded: {len(image_files)}", flush=True)
            return True
        except Exception as exc:
            print(f"image upload skipped: {type(exc).__name__}: {exc}", flush=True)
            continue

    for text in ["\u6dfb\u52a0\u9996\u56fe", "\u5b9d\u8d1d\u56fe\u7247", "\u6dfb\u52a0\u56fe\u7247"]:
        try:
            locator = page.get_by_text(text, exact=False).first
            if not locator.count():
                continue
            with page.expect_file_chooser(timeout=3000) as chooser_info:
                locator.click(timeout=1000)
            chooser_info.value.set_files(image_files)
            print(f"images uploaded by file chooser: {len(image_files)}", flush=True)
            return True
        except Exception as exc:
            print(f"file chooser upload skipped: {type(exc).__name__}: {exc}", flush=True)
    return False


def fill_sku_specs(page: Any, product: dict[str, Any]) -> bool:
    spec_groups = build_publish_spec_groups(product)
    sku_image_files = build_sku_image_files(product)
    sku_items = [
        {
            "name": str(sku.get("sku_name") or "").strip(),
            "price": str(sku.get("price") or ""),
            "stock": str(sku.get("stock") or 0),
            "image": sku_image_files[index] if index < len(sku_image_files) else "",
            "specValues": sku.get("spec_values") or [],
        }
        for index, sku in enumerate(product.get("skus") or [])
        if str(sku.get("sku_name") or "").strip()
    ]
    if len(sku_items) <= 1 or not spec_groups:
        return False

    for index, group in enumerate(spec_groups):
        click_sku_spec_entry(page)
        page.wait_for_timeout(600)
        if not choose_sku_spec_type(page, group["name"]):
            print(f"sku spec type not created: {group['name']}", flush=True)
            return False
        page.wait_for_timeout(600)
        if not fill_sku_values_with_keyboard(page, group["values"]):
            print(f"sku spec values not fully filled for group: {group['name']}", flush=True)
            return False
        page.wait_for_timeout(700)

    upload_sku_value_images(page, [sku["image"] for sku in sku_items])

    for frame in page.frames:
        try:
            result = frame.evaluate(SKU_SPEC_FILL_SCRIPT, {"skus": sku_items, "specGroups": spec_groups})
            if result and result.get("ok"):
                print(f"sku specs filled: {result}", flush=True)
                return True
            print(f"sku specs not filled in frame: {result}", flush=True)
        except Exception as exc:
            print(f"sku specs fill skipped: {type(exc).__name__}: {exc}", flush=True)
    return False


def build_publish_spec_groups(product: dict[str, Any]) -> list[dict[str, Any]]:
    groups = []
    for group in product.get("spec_groups") or []:
        values = [
            str(value.get("value_name") or value.get("value") or "").strip()
            for value in group.get("values", [])
            if str(value.get("value_name") or value.get("value") or "").strip()
        ]
        name = str(group.get("spec_name") or group.get("name") or "").strip()
        if name and values:
            groups.append({"name": name, "values": values})
    if groups:
        return groups

    skus = [
        str(sku.get("sku_name") or "").strip()
        for sku in product.get("skus") or []
        if str(sku.get("sku_name") or "").strip()
    ]
    if len(skus) > 1:
        return [{"name": "商品类型", "values": skus}]
    return []


def choose_sku_spec_type(page: Any, spec_type: str) -> bool:
    if choose_custom_sku_spec_type(page, spec_type):
        print(f"sku spec type created by custom flow: {spec_type}", flush=True)
        return True

    selectors = [
        "input[id^='itemProperties_'][id$='_propertyName']",
        "input[placeholder*='请选择规格类型']",
        "input[placeholder*='规格类型']",
        "input[role='combobox']",
        "[class*='select'] input",
    ]
    for selector in selectors:
        try:
            locators = page.locator(selector)
            for index in range(locators.count()):
                locator = locators.nth(index)
                if not locator.is_visible(timeout=500):
                    continue
                try:
                    current_value = (locator.input_value(timeout=300) or "").strip()
                except Exception:
                    current_value = ""
                if current_value and current_value != spec_type:
                    continue
                locator.click(timeout=1000)
                page.wait_for_timeout(400)
                if try_type_custom_spec_in_combobox(page, locator, spec_type):
                    print(f"sku spec type created by combobox typing: {spec_type}", flush=True)
                    return True
                option = page.get_by_text(spec_type, exact=True).last
                if option.count() and option.is_visible(timeout=1000):
                    option.click(timeout=1000)
                    print(f"sku spec type selected by ui: {spec_type}", flush=True)
                    return True
                if click_custom_spec_type_option(page):
                    page.wait_for_timeout(400)
                    if fill_custom_spec_type_input(page, spec_type):
                        print(f"sku spec type created by ui: {spec_type}", flush=True)
                        return True
        except Exception as exc:
            print(f"sku spec type ui select skipped: {type(exc).__name__}: {exc}", flush=True)

    for frame in page.frames:
        try:
            result = frame.evaluate(SKU_SPEC_TYPE_SCRIPT, {"specType": spec_type})
            if result and result.get("ok"):
                print(f"sku spec type selected by script: {result}", flush=True)
                return True
            print(f"sku spec type script not selected: {result}", flush=True)
        except Exception as exc:
            print(f"sku spec type script skipped: {type(exc).__name__}: {exc}", flush=True)
    return False


def choose_custom_sku_spec_type(page: Any, spec_type: str) -> bool:
    try:
        point = page.evaluate(SKU_SPEC_TYPE_TRIGGER_POINT_SCRIPT)
        if not point:
            return False
        page.mouse.click(point["x"], point["y"])
        page.wait_for_timeout(500)
        option = page.get_by_text(spec_type, exact=True).last
        if option.count() and option.is_visible(timeout=500):
            option.click(timeout=1000)
            return True
        if not click_custom_spec_type_option(page):
            print(f"custom spec type link not found after opening selector: {spec_type}", flush=True)
            return False
        page.wait_for_timeout(500)
        if fill_active_or_custom_input(page, spec_type):
            return True
        page.keyboard.type(spec_type, delay=40)
        page.keyboard.press("Enter")
        page.wait_for_timeout(800)
        return is_sku_spec_type_present(page, spec_type)
    except Exception as exc:
        print(f"custom sku spec type flow skipped: {type(exc).__name__}: {exc}", flush=True)
        return False


def try_type_custom_spec_in_combobox(page: Any, locator: Any, spec_type: str) -> bool:
    try:
        locator.click(timeout=1000)
        page.keyboard.type(spec_type, delay=40)
        page.wait_for_timeout(500)
        if click_custom_spec_type_option(page):
            page.wait_for_timeout(300)
        page.keyboard.press("Enter")
        page.wait_for_timeout(800)
        return is_sku_spec_type_present(page, spec_type)
    except Exception as exc:
        print(f"sku spec type combobox typing skipped: {type(exc).__name__}: {exc}", flush=True)
    return False


def fill_active_or_custom_input(page: Any, spec_type: str) -> bool:
    for frame in page.frames:
        try:
            result = frame.evaluate(CUSTOM_SPEC_TYPE_FILL_SCRIPT, {"specType": spec_type})
            if result and result.get("ok"):
                print(f"custom spec type filled by script: {result}", flush=True)
                page.wait_for_timeout(500)
                return True
            print(f"custom spec type fill script not applied: {result}", flush=True)
        except Exception as exc:
            print(f"custom spec type fill script skipped: {type(exc).__name__}: {exc}", flush=True)
    return False


def is_sku_spec_type_present(page: Any, spec_type: str) -> bool:
    try:
        text = page.locator("body").inner_text(timeout=1000)
        if spec_type in text:
            return True
    except Exception:
        pass

    for selector in ["input[role='combobox']", "input[type='search']", "input[type='text']"]:
        try:
            locators = page.locator(selector)
            for index in range(locators.count()):
                value = (locators.nth(index).input_value(timeout=300) or "").strip()
                if value == spec_type:
                    return True
        except Exception:
            continue
    return False


def click_custom_spec_type_option(page: Any) -> bool:
    for text in ["输入自定义类型", "自定义类型", "自定义"]:
        try:
            locator = page.get_by_text(text, exact=False).last
            if locator.count() and locator.is_visible(timeout=500):
                locator.click(timeout=1200)
                print(f"clicked custom spec type option: {text}", flush=True)
                return True
        except Exception as exc:
            print(f"custom spec type option click skipped: {type(exc).__name__}: {exc}", flush=True)

    for frame in page.frames:
        try:
            result = frame.evaluate(CUSTOM_SPEC_TYPE_CLICK_SCRIPT)
            if result and result.get("clicked"):
                print(f"clicked custom spec type option by script: {result}", flush=True)
                return True
        except Exception as exc:
            print(f"custom spec type option script skipped: {type(exc).__name__}: {exc}", flush=True)
    try:
        point = page.evaluate(CUSTOM_SPEC_TYPE_POINT_SCRIPT)
        if point and point.get("x") is not None and point.get("y") is not None:
            page.mouse.click(point["x"], point["y"])
            print(f"clicked custom spec type option by point: {point}", flush=True)
            return True
    except Exception as exc:
        print(f"custom spec type option point click skipped: {type(exc).__name__}: {exc}", flush=True)
    return False


def fill_custom_spec_type_input(page: Any, spec_type: str) -> bool:
    selectors = [
        "input[placeholder*='自定义']",
        "input[placeholder*='规格类型']",
        "input[placeholder*='请输入']",
        "input[type='text']",
        "input[type='search']",
    ]
    for selector in selectors:
        try:
            locators = page.locator(selector)
            for index in range(locators.count()):
                locator = locators.nth(index)
                if not locator.is_visible(timeout=300):
                    continue
                current = ""
                try:
                    current = locator.input_value(timeout=300).strip()
                except Exception:
                    pass
                if current:
                    continue
                locator.click(timeout=1000)
                locator.fill(spec_type, timeout=1500)
                locator.press("Enter", timeout=500)
                locator.blur(timeout=500)
                return True
        except Exception as exc:
            print(f"custom spec type fill skipped: {type(exc).__name__}: {exc}", flush=True)
    try:
        page.keyboard.type(spec_type, delay=40)
        page.keyboard.press("Enter")
        return True
    except Exception as exc:
        print(f"custom spec type keyboard fill skipped: {type(exc).__name__}: {exc}", flush=True)
    return False


def fill_sku_values_with_keyboard(page: Any, values: list[Any]) -> bool:
    filled = 0
    for item in values:
        value = str(item.get("name") if isinstance(item, dict) else item).strip()
        if not value:
            continue
        if fill_next_sku_value_input(page, value):
            filled += 1
            page.wait_for_timeout(350)
    if filled:
        print(f"sku values filled by ui: {filled}/{len(values)}", flush=True)
    return filled == len(values)


def fill_next_sku_value_input(page: Any, value: str) -> bool:
    selectors = [
        "input[placeholder*='具体的角色']",
        "input[placeholder*='角色']",
        "input[placeholder*='规格值']",
        "input[placeholder*='请输入具体']",
        "input[placeholder*='请输入']",
    ]
    for selector in selectors:
        try:
            locators = page.locator(selector)
            count = locators.count()
            for index in range(count):
                locator = locators.nth(index)
                if not locator.is_visible(timeout=300):
                    continue
                current = (locator.input_value(timeout=300) or "").strip()
                if current:
                    continue
                locator.click(timeout=1000)
                locator.fill(value, timeout=1500)
                locator.press("Enter", timeout=500)
                locator.blur(timeout=500)
                print(f"sku value filled: {value}", flush=True)
                return True
        except Exception as exc:
            print(f"sku value ui fill skipped: {type(exc).__name__}: {exc}", flush=True)
    return False


def upload_sku_value_images(page: Any, image_files: list[str]) -> bool:
    files = [path for path in image_files if path]
    if not files:
        return False

    uploaded = 0
    for frame in page.frames:
        try:
            inputs = frame.locator("input[type='file']")
            count = inputs.count()
            # The first file input is usually the main product image. Spec-value image inputs
            # are created after enabling "支持添加图片", so start after the main uploader.
            start_index = 1 if count > 1 else 0
            for index, image_path in enumerate(image_files):
                if not image_path:
                    continue
                target_index = start_index + index
                if target_index >= count:
                    break
                inputs.nth(target_index).set_input_files(image_path, timeout=3000)
                uploaded += 1
            if uploaded:
                print(f"sku value images uploaded by file inputs: {uploaded}", flush=True)
                return True
        except Exception as exc:
            print(f"sku image file input upload skipped: {type(exc).__name__}: {exc}", flush=True)

    for index, image_path in enumerate(image_files):
        if not image_path:
            continue
        try:
            result = page.evaluate(SKU_IMAGE_BUTTON_POINT_SCRIPT, {"index": index})
            if not result or result.get("x") is None:
                continue
            with page.expect_file_chooser(timeout=2500) as chooser_info:
                page.mouse.click(result["x"], result["y"])
            chooser_info.value.set_files(image_path)
            uploaded += 1
            page.wait_for_timeout(300)
        except Exception as exc:
            print(f"sku image chooser upload skipped for {index}: {type(exc).__name__}: {exc}", flush=True)

    if uploaded:
        print(f"sku value images uploaded by chooser: {uploaded}", flush=True)
    return uploaded > 0


def click_sku_spec_entry(page: Any) -> bool:
    click_texts = [
        "添加规格类型",
        "商品规格",
        "添加规格",
        "+ 添加规格类型",
    ]
    for text in click_texts:
        try:
            locator = page.get_by_text(text, exact=False).first
            if locator.count() and locator.is_visible(timeout=500):
                locator.scroll_into_view_if_needed(timeout=1000)
                locator.click(timeout=1500)
                print(f"clicked sku spec entry: {text}", flush=True)
                return True
        except Exception as exc:
            print(f"sku spec entry click skipped: {type(exc).__name__}: {exc}", flush=True)
    for frame in page.frames:
        try:
            result = frame.evaluate(SKU_SPEC_CLICK_SCRIPT)
            if result and result.get("clicked"):
                print(f"clicked sku spec entry by script: {result}", flush=True)
                return True
        except Exception as exc:
            print(f"sku spec entry script skipped: {type(exc).__name__}: {exc}", flush=True)
    return False


def dump_editable_debug(page: Any) -> None:
    for index, frame in enumerate(page.frames):
        try:
            items = frame.evaluate(EDITABLE_DEBUG_SCRIPT)
            print(f"frame {index} url={frame.url} editable_count={len(items)}", flush=True)
            for item in items[:20]:
                print(f"editable: {item}", flush=True)
        except Exception as exc:
            print(f"debug skipped for frame {index}: {type(exc).__name__}: {exc}", flush=True)


def keep_browser_alive(page: Any) -> None:
    while True:
        try:
            page.wait_for_timeout(1000)
        except Exception:
            return


QUICK_ENTER_CLICK_SCRIPT = """
() => {
  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none" && rect.width > 1 && rect.height > 1;
  };
  const candidates = [...document.querySelectorAll("button, div, span, a")]
    .filter(visible)
    .filter((el) => ["快速进入", "进入工作台", "进入"].includes((el.innerText || el.textContent || "").trim()));
  const target = candidates[0];
  if (!target) return { clicked: false, reason: "quick entry not found" };
  target.scrollIntoView({ block: "center", inline: "nearest" });
  target.click();
  return { clicked: true, text: (target.innerText || target.textContent || "").trim() };
}
"""


CATEGORY_CURRENT_SCRIPT = """
() => {
  const text = document.body?.innerText || "";
  const match = text.match(/分类\\s*\\*?\\s*([^\\n]+)/);
  if (!match) return { selected: "" };
  return { selected: match[1].trim().split(/\\s+/)[0] || "" };
}
"""


CATEGORY_TRIGGER_POINT_SCRIPT = """
() => {
  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none" && rect.width > 1 && rect.height > 1;
  };
  const label = [...document.querySelectorAll("label, div, span, p")]
    .filter(visible)
    .map((el) => ({ el, text: (el.innerText || el.textContent || "").trim(), rect: el.getBoundingClientRect() }))
    .filter((item) => item.text === "分类" || item.text === "分类*" || item.text.includes("分类 *"))
    .sort((a, b) => a.rect.top - b.rect.top)[0];
  const labelTop = label ? label.rect.top : 0;
  const candidates = [...document.querySelectorAll(".ant-select, .ant-select-selector, [role='combobox'], input[role='combobox']")]
    .filter(visible)
    .map((el) => {
      const wrap = el.closest(".ant-select, .ant-select-selector") || el;
      const rect = wrap.getBoundingClientRect();
      const text = [
        wrap.innerText,
        wrap.textContent,
        el.getAttribute("aria-label"),
        el.getAttribute("placeholder"),
        wrap.parentElement?.innerText,
      ].filter(Boolean).join(" ");
      let score = 0;
      if (rect.top > labelTop) score += 8;
      if (rect.top - labelTop < 160 && rect.top - labelTop > -10) score += 12;
      if (text.includes("游戏动漫") || text.includes("其他闲置")) score += 20;
      if (text.includes("规格类型") || text.includes("商品类型")) score -= 30;
      return { el: wrap, rect, score, text: text.slice(0, 120) };
    })
    .filter((item) => item.score > 0)
    .sort((a, b) => b.score - a.score || a.rect.top - b.rect.top);
  const target = candidates[0];
  if (!target) return null;
  target.el.scrollIntoView({ block: "center", inline: "nearest" });
  const rect = target.el.getBoundingClientRect();
  return {
    x: rect.left + Math.min(rect.width - 12, Math.max(12, rect.width / 2)),
    y: rect.top + rect.height / 2,
    text: target.text,
    score: target.score,
  };
}
"""


CATEGORY_OPTION_CLICK_SCRIPT = """
({ categoryName }) => {
  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none" && rect.width > 1 && rect.height > 1;
  };
  const candidates = [...document.querySelectorAll(".ant-select-item-option, [role='option'], li, div, span")]
    .filter(visible)
    .map((el) => ({
      el,
      text: (el.innerText || el.textContent || "").trim(),
      area: el.getBoundingClientRect().width * el.getBoundingClientRect().height,
    }))
    .filter((item) => item.text === categoryName || item.text.includes(categoryName))
    .sort((a, b) => a.area - b.area);
  const target = candidates[0]?.el;
  if (!target) return { clicked: false, reason: "option not found" };
  target.scrollIntoView({ block: "center", inline: "nearest" });
  target.click();
  return { clicked: true, text: (target.innerText || target.textContent || "").trim().slice(0, 80) };
}
"""


CATEGORY_SELECT_SCRIPT = """
({ categoryName }) => {
  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none" && rect.width > 1 && rect.height > 1;
  };
  const trigger = [...document.querySelectorAll(".ant-select, .ant-select-selector")]
    .filter(visible)
    .find((el) => {
      const text = [el.innerText, el.textContent, el.parentElement?.innerText].filter(Boolean).join(" ");
      return (text.includes("游戏动漫") || text.includes("其他闲置")) && !text.includes("规格类型");
    });
  if (!trigger) return { ok: false, reason: "category trigger not found" };
  trigger.scrollIntoView({ block: "center", inline: "nearest" });
  trigger.click();
  const target = [...document.querySelectorAll(".ant-select-item-option, [role='option'], li, div, span")]
    .filter(visible)
    .find((el) => ((el.innerText || el.textContent || "").trim()).includes(categoryName));
  if (!target) return { ok: false, reason: "category option not found" };
  target.click();
  return { ok: true, text: (target.innerText || target.textContent || "").trim().slice(0, 80) };
}
"""


CUSTOM_SPEC_TYPE_CLICK_SCRIPT = """
() => {
  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none" && rect.width > 1 && rect.height > 1;
  };
  const candidates = [...document.querySelectorAll("a, button, span, div, p")]
    .filter(visible)
    .map((el) => ({
      el,
      text: (el.innerText || el.textContent || "").trim(),
      area: el.getBoundingClientRect().width * el.getBoundingClientRect().height,
    }))
    .filter((item) => item.text.includes("自定义"))
    .sort((a, b) => a.area - b.area);
  const target = candidates[0]?.el;
  if (!target) return { clicked: false, reason: "custom link not found" };
  target.scrollIntoView({ block: "center", inline: "nearest" });
  target.click();
  return { clicked: true, text: (target.innerText || target.textContent || "").trim().slice(0, 80) };
}
"""


SKU_SPEC_TYPE_TRIGGER_POINT_SCRIPT = """
() => {
  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none" && rect.width > 1 && rect.height > 1;
  };
  const inputs = [...document.querySelectorAll("input[id^='itemProperties_'][id$='_propertyName'], input[role='combobox']")]
    .filter(visible)
    .map((input) => {
      const rect = input.getBoundingClientRect();
      const wrap = input.closest(".ant-select, .ant-select-selector, [class*='select']") || input;
      const wrapRect = wrap.getBoundingClientRect();
      const text = [
        input.id,
        input.getAttribute("placeholder"),
        input.getAttribute("aria-controls"),
        wrap.innerText,
        wrap.parentElement?.innerText,
      ].filter(Boolean).join(" ");
      let score = 0;
      if (input.id.includes("itemProperties_")) score += 20;
      if (text.includes("请选择规格类型") || text.includes("规格类型")) score += 10;
      if (text.includes("分类")) score -= 20;
      if (text.includes("游戏动漫")) score -= 20;
      return {
        input,
        wrap,
        score,
        x: wrapRect.left + Math.min(wrapRect.width - 12, Math.max(12, wrapRect.width / 2)),
        y: wrapRect.top + wrapRect.height / 2,
        text: text.slice(0, 120),
        top: rect.top,
      };
    })
    .sort((a, b) => b.score - a.score || a.top - b.top);
  const target = inputs[0];
  if (!target || target.score < 1) return null;
  target.wrap.scrollIntoView({ block: "center", inline: "nearest" });
  const rect = target.wrap.getBoundingClientRect();
  return {
    x: rect.left + Math.min(rect.width - 12, Math.max(12, rect.width / 2)),
    y: rect.top + rect.height / 2,
    text: target.text,
    score: target.score,
  };
}
"""


CUSTOM_SPEC_TYPE_FILL_SCRIPT = """
({ specType }) => {
  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none" && rect.width > 1 && rect.height > 1;
  };
  const setValue = (el, value) => {
    el.focus();
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
    if (setter) setter.call(el, value);
    else el.value = value;
    for (const eventName of ["input", "change", "keyup"]) {
      el.dispatchEvent(new Event(eventName, { bubbles: true }));
    }
    el.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", bubbles: true }));
    el.dispatchEvent(new KeyboardEvent("keyup", { key: "Enter", code: "Enter", bubbles: true }));
  };
  const active = document.activeElement;
  const inputs = [
    active,
    ...document.querySelectorAll("input:not([type='hidden']):not([disabled]), textarea:not([disabled])"),
  ].filter((el) => el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA"))
    .filter(visible)
    .map((el) => {
      const text = [
        el.id,
        el.getAttribute("placeholder"),
        el.getAttribute("aria-label"),
        el.closest(".ant-modal, .ant-popover, .ant-select-dropdown, .ant-select")?.innerText,
        el.parentElement?.innerText,
      ].filter(Boolean).join(" ");
      let score = 0;
      if (el === active) score += 20;
      if (text.includes("自定义")) score += 20;
      if (text.includes("规格类型")) score += 12;
      if (el.readOnly) score -= 8;
      if ((el.value || "").trim()) score -= 20;
      if (text.includes("价格") || text.includes("库存") || text.includes("分类")) score -= 30;
      return { el, score, text: text.slice(0, 120) };
    })
    .sort((a, b) => b.score - a.score);
  const target = inputs[0];
  if (!target || target.score < 1) return { ok: false, reason: "custom input not found" };
  setValue(target.el, specType);
  target.el.blur();
  return { ok: true, score: target.score, text: target.text };
}
"""


SKU_IMAGE_BUTTON_POINT_SCRIPT = """
({ index }) => {
  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none" && rect.width > 1 && rect.height > 1;
  };
  const candidates = [...document.querySelectorAll("button, span, div")]
    .filter(visible)
    .map((el) => {
      const rect = el.getBoundingClientRect();
      const text = [
        el.innerText,
        el.textContent,
        el.getAttribute("aria-label"),
        el.getAttribute("title"),
        el.className,
        el.parentElement?.innerText,
      ].filter(Boolean).join(" ");
      let score = 0;
      if (/图片|上传|image|picture|photo|camera/i.test(text)) score += 10;
      if ((el.querySelector("svg") || el.querySelector("img"))) score += 4;
      if (text.includes("删除")) score -= 20;
      if (rect.width > 24 && rect.width < 80 && rect.height > 24 && rect.height < 80) score += 4;
      return { el, score, x: rect.left + rect.width / 2, y: rect.top + rect.height / 2, text: text.slice(0, 80) };
    })
    .filter((item) => item.score > 0)
    .sort((a, b) => a.y - b.y || a.x - b.x);
  const target = candidates[index];
  if (!target) return null;
  target.el.scrollIntoView({ block: "center", inline: "nearest" });
  const rect = target.el.getBoundingClientRect();
  return { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2, text: target.text, score: target.score };
}
"""


CUSTOM_SPEC_TYPE_POINT_SCRIPT = """
() => {
  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none" && rect.width > 1 && rect.height > 1;
  };
  const candidates = [...document.querySelectorAll("a, button, span, div, p, li")]
    .filter(visible)
    .map((el) => {
      const rect = el.getBoundingClientRect();
      return {
        el,
        text: (el.innerText || el.textContent || "").trim(),
        area: rect.width * rect.height,
        x: rect.left + rect.width / 2,
        y: rect.top + rect.height / 2,
      };
    })
    .filter((item) => item.text.includes("输入自定义类型") || item.text.includes("无合适选项") || item.text.includes("自定义"))
    .sort((a, b) => a.area - b.area);
  const target = candidates[0];
  if (!target) return null;
  target.el.scrollIntoView({ block: "center", inline: "nearest" });
  const rect = target.el.getBoundingClientRect();
  return {
    x: rect.left + rect.width / 2,
    y: rect.top + rect.height / 2,
    text: target.text.slice(0, 80),
  };
}
"""


SKU_SPEC_CLICK_SCRIPT = """
() => {
  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none" && rect.width > 1 && rect.height > 1;
  };
  const candidates = [...document.querySelectorAll("button, div, span")]
    .filter(visible)
    .filter((el) => {
      const text = (el.innerText || el.textContent || "").trim();
      return text.includes("添加规格类型") || text === "商品规格" || text.includes("添加规格");
    });
  const target = candidates.find((el) => (el.innerText || "").includes("添加规格类型")) || candidates[0];
  if (!target) return { clicked: false, reason: "not found" };
  target.scrollIntoView({ block: "center", inline: "nearest" });
  target.click();
  return { clicked: true, text: (target.innerText || target.textContent || "").trim().slice(0, 80) };
}
"""


SKU_SPEC_TYPE_SCRIPT = """
({ specType }) => {
  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none" && rect.width > 1 && rect.height > 1;
  };
  const candidates = [...document.querySelectorAll("input, [role='combobox'], [class*='select'], div, span")]
    .filter(visible)
    .filter((el) => {
      const text = [
        el.getAttribute("placeholder"),
        el.getAttribute("aria-label"),
        el.innerText,
        el.parentElement?.innerText,
      ].filter(Boolean).join(" ");
      return text.includes("请选择规格类型") || text.includes("规格类型");
    });
  const target = candidates[0];
  if (!target) return { ok: false, reason: "selector not found" };
  target.scrollIntoView({ block: "center", inline: "nearest" });
  target.click();

  const options = [...document.querySelectorAll("div, span, li")]
    .filter(visible)
    .filter((el) => (el.innerText || el.textContent || "").trim() === specType);
  const option = options[options.length - 1];
  if (!option) {
    const custom = [...document.querySelectorAll("div, span, li, a")]
      .filter(visible)
      .map((el) => ({
        el,
        text: (el.innerText || el.textContent || "").trim(),
        area: el.getBoundingClientRect().width * el.getBoundingClientRect().height,
      }))
      .filter((item) => item.text.includes("自定义"))
      .sort((a, b) => a.area - b.area)[0]?.el;
    if (!custom) return { ok: false, reason: "option not found" };
    custom.scrollIntoView({ block: "center", inline: "nearest" });
    custom.click();
    const inputs = [...document.querySelectorAll("input:not([type='hidden']):not([disabled])")]
      .filter(visible);
    const input = inputs.find((el) => !(el.value || "").trim()) || inputs[0];
    if (!input) return { ok: false, reason: "custom input not found" };
    input.focus();
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
    if (setter) setter.call(input, specType);
    else input.value = specType;
    for (const eventName of ["input", "change", "keyup"]) {
      input.dispatchEvent(new Event(eventName, { bubbles: true }));
    }
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    input.dispatchEvent(new KeyboardEvent("keyup", { key: "Enter", bubbles: true }));
    input.blur();
    return { ok: true, specType, custom: true };
  }
  option.scrollIntoView({ block: "center", inline: "nearest" });
  option.click();
  return { ok: true, specType };
}
"""


SKU_SPEC_FILL_SCRIPT = """
({ skus, specGroups }) => {
  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none" && rect.width > 1 && rect.height > 1;
  };
  const setValue = (el, value) => {
    el.scrollIntoView({ block: "center", inline: "nearest" });
    el.focus();
    if (el.isContentEditable || el.getAttribute("role") === "textbox") {
      const selection = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(el);
      selection.removeAllRanges();
      selection.addRange(range);
      document.execCommand("insertText", false, String(value));
      if (!(el.innerText || el.textContent || "").includes(String(value))) {
        el.innerText = String(value);
      }
    } else {
      const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
      if (setter) setter.call(el, String(value));
      else el.value = String(value);
    }
    for (const eventName of ["input", "change", "keyup", "blur"]) {
      el.dispatchEvent(new Event(eventName, { bubbles: true }));
    }
  };
  const textOf = (el) => [
    el.getAttribute("placeholder"),
    el.getAttribute("aria-label"),
    el.getAttribute("name"),
    el.closest("label")?.innerText,
    el.parentElement?.innerText,
    el.parentElement?.parentElement?.innerText,
    el.parentElement?.parentElement?.parentElement?.innerText,
  ].filter(Boolean).join(" ");
  const clickByText = (needles) => {
    const items = [...document.querySelectorAll("button, div, span")]
      .filter(visible)
      .filter((el) => needles.some((needle) => (el.innerText || el.textContent || "").includes(needle)));
    const target = items.find((el) => !/发布$/.test((el.innerText || "").trim())) || items[0];
    if (!target) return false;
    target.scrollIntoView({ block: "center", inline: "nearest" });
    target.click();
    return true;
  };

  const pageText = document.body.innerText || "";
  if (!pageText.includes("商品规格")) return { ok: false, reason: "no spec section" };

  let inputs = [...document.querySelectorAll("input:not([type='hidden']):not([disabled]), textarea:not([disabled]), [contenteditable='true'], [role='textbox']")]
    .filter(visible);
  const valueInputs = inputs.filter((el) => {
    const text = textOf(el);
    const current = (el.value || el.innerText || "").trim();
    return !current &&
      /具体的角色|规格值|规格项|属性值|选项|请输入/.test(text) &&
      !/规格类型|属性名|价格|原价|库存|运费|标题|描述/.test(text);
  });
  let expectedValueCount = 0;
  for (const group of (specGroups || [])) expectedValueCount += group.values.length;

  const allInputs = [...document.querySelectorAll("input:not([type='hidden']):not([disabled])")].filter(visible);
  const rectOf = (el) => el.getBoundingClientRect();
  const priceTitle = [...document.querySelectorAll("h1, h2, h3, div, span")]
    .filter(visible)
    .filter((el) => (el.innerText || el.textContent || "").trim() === "价格")
    .sort((a, b) => rectOf(a).top - rectOf(b).top)[0];
  const minY = priceTitle ? rectOf(priceTitle).top : 0;
  const sortedAfterPrice = allInputs
    .filter((el) => rectOf(el).top > minY - 2)
    .sort((a, b) => rectOf(a).top - rectOf(b).top || rectOf(a).left - rectOf(b).left);
  const isSpecValueInput = (el) => /具体的|规格值|请输入/.test((el.getAttribute("placeholder") || "") + " " + textOf(el));
  const priceInputs = sortedAfterPrice.filter((el) => {
    const placeholder = el.getAttribute("placeholder") || "";
    return placeholder === "0.00" && !isSpecValueInput(el);
  });
  let stockInputs = sortedAfterPrice.filter((el) => {
    const placeholder = el.getAttribute("placeholder") || "";
    const rect = rectOf(el);
    return (placeholder === "0" || placeholder === "1" || /库存|数量/.test(textOf(el))) &&
      rect.left > (priceInputs[0] ? rectOf(priceInputs[0]).left : 0) &&
      !isSpecValueInput(el);
  });
  if (stockInputs.length < skus.length && priceInputs.length) {
    stockInputs = priceInputs.map((priceInput) => {
      const pRect = rectOf(priceInput);
      return sortedAfterPrice.find((input) => {
        const rect = rectOf(input);
        return input !== priceInput &&
          Math.abs(rect.top - pRect.top) < 12 &&
          rect.left > pRect.left &&
          !isSpecValueInput(input);
      });
    }).filter(Boolean);
  }
  let sequentialFilled = 0;
  skus.forEach((sku, index) => {
    if (priceInputs[index]) {
      setValue(priceInputs[index], sku.price);
      sequentialFilled += 1;
    }
    if (stockInputs[index]) setValue(stockInputs[index], sku.stock);
  });

  return {
    ok: Boolean(sequentialFilled >= skus.length),
    skuCount: skus.length,
    specGroupCount: (specGroups || []).length,
    expectedValueCount,
    valueInputCount: valueInputs.length,
    rowFilled: sequentialFilled,
    priceInputCount: priceInputs.length,
    stockInputCount: stockInputs.length,
  };
}
"""


SEMANTIC_FILL_SCRIPT = """
({ field, value, keywords }) => {
  const editableSelector = "input:not([type='hidden']):not([disabled]), textarea:not([disabled]), [contenteditable='true'], [role='textbox']";
  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none" && rect.width > 1 && rect.height > 1;
  };
  const textOf = (el) => [
    el.getAttribute("name"),
    el.getAttribute("placeholder"),
    el.getAttribute("aria-label"),
    el.getAttribute("title"),
    el.getAttribute("data-testid"),
    el.id,
    el.className,
    el.closest("label")?.innerText,
    el.parentElement?.innerText,
    el.parentElement?.parentElement?.innerText,
  ].filter(Boolean).join(" ").toLowerCase();
  const setValue = (el) => {
    el.focus();
    if (el.isContentEditable || el.getAttribute("role") === "textbox") {
      el.innerText = value;
    } else {
      const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
      if (setter) setter.call(el, value);
      else el.value = value;
    }
    el.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: value }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    el.blur();
  };
  const score = (el) => {
    const haystack = textOf(el);
    let points = 0;
    for (const key of keywords) {
      if (haystack.includes(String(key).toLowerCase())) points += 10;
    }
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute("type") || "").toLowerCase();
    if (field === "price" && (type === "number" || haystack.includes("price"))) points += 5;
    if (field === "description" && (tag === "textarea" || el.isContentEditable)) points += 5;
    if (field === "title" && tag === "input" && type !== "number") points += 4;
    return points;
  };
  const candidates = [...document.querySelectorAll(editableSelector)].filter(visible)
    .map((el, index) => ({ el, index, points: score(el), tag: el.tagName, type: el.getAttribute("type"), text: textOf(el).slice(0, 160) }))
    .filter((item) => item.points > 0)
    .sort((a, b) => b.points - a.points);
  if (!candidates.length) return { ok: false };
  setValue(candidates[0].el);
  return { ok: true, index: candidates[0].index, points: candidates[0].points, tag: candidates[0].tag, type: candidates[0].type, text: candidates[0].text };
}
"""


ORDER_FILL_SCRIPT = """
({ value, preferText, preferNumber, preferTextarea, usedOrder }) => {
  const editableSelector = "input:not([type='hidden']):not([disabled]), textarea:not([disabled]), [contenteditable='true'], [role='textbox']";
  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none" && rect.width > 1 && rect.height > 1;
  };
  const setValue = (el) => {
    el.focus();
    if (el.isContentEditable || el.getAttribute("role") === "textbox") {
      el.innerText = value;
    } else {
      const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
      if (setter) setter.call(el, value);
      else el.value = value;
    }
    el.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: value }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    el.blur();
  };
  let items = [...document.querySelectorAll(editableSelector)].filter(visible);
  if (preferNumber) items = items.filter((el) => (el.getAttribute("type") || "").toLowerCase() === "number").concat(items);
  if (preferTextarea) items = items.filter((el) => el.tagName.toLowerCase() === "textarea" || el.isContentEditable).concat(items);
  if (preferText) items = items.filter((el) => el.tagName.toLowerCase() === "input" && (el.getAttribute("type") || "text").toLowerCase() !== "number").concat(items);
  const unique = [...new Set(items)];
  const target = unique[Math.min(usedOrder, unique.length - 1)];
  if (!target) return { ok: false };
  setValue(target);
  return { ok: true, index: usedOrder, tag: target.tagName, type: target.getAttribute("type"), placeholder: target.getAttribute("placeholder") };
}
"""


EDITABLE_DEBUG_SCRIPT = """
() => {
  const editableSelector = "input:not([type='hidden']), textarea, [contenteditable='true'], [role='textbox']";
  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none" && rect.width > 1 && rect.height > 1;
  };
  return [...document.querySelectorAll(editableSelector)].filter(visible).map((el, index) => ({
    index,
    tag: el.tagName,
    type: el.getAttribute("type"),
    name: el.getAttribute("name"),
    placeholder: el.getAttribute("placeholder"),
    aria: el.getAttribute("aria-label"),
    role: el.getAttribute("role"),
    text: (el.innerText || el.value || el.parentElement?.innerText || "").slice(0, 120),
  }));
}
"""


DOM_INDEX_FILL_SCRIPT = """
({ value, field }) => {
  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none" && rect.width > 1 && rect.height > 1;
  };
  const setNativeValue = (el, nextValue) => {
    el.scrollIntoView({ block: "center", inline: "nearest" });
    el.focus();
    if (el.isContentEditable || el.getAttribute("role") === "textbox") {
      const selection = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(el);
      selection.removeAllRanges();
      selection.addRange(range);
      document.execCommand("insertText", false, nextValue);
      if (!(el.innerText || el.textContent || "").includes(nextValue)) {
        el.innerText = nextValue;
      }
    } else {
      const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
      if (setter) setter.call(el, nextValue);
      else el.value = nextValue;
    }
    for (const eventName of ["input", "change", "keyup", "blur"]) {
      el.dispatchEvent(new Event(eventName, { bubbles: true }));
    }
  };

  const editables = [...document.querySelectorAll("input:not([type='hidden']):not([disabled]), textarea:not([disabled]), [contenteditable='true'], [role='textbox']")].filter(visible);
  let target = null;
  if (field === "description") {
    target = editables.find((el) => el.isContentEditable || el.getAttribute("role") === "textbox" || el.tagName === "TEXTAREA");
  }
  if (field === "price") {
    target = editables.find((el) => el.tagName === "INPUT" && (el.getAttribute("placeholder") || "") === "0.00");
    if (!target) target = editables.find((el) => el.tagName === "INPUT" && (el.getAttribute("type") || "text") !== "radio");
  }
  if (!target) return { ok: false, editableCount: editables.length };
  setNativeValue(target, value);
  return {
    ok: true,
    field,
    tag: target.tagName,
    type: target.getAttribute("type"),
    placeholder: target.getAttribute("placeholder"),
    text: (target.innerText || target.value || "").slice(0, 80),
    editableCount: editables.length,
  };
}
"""


GOOFISH_SPECIFIC_FILL_SCRIPT = """
({ name, description, price, skipSinglePrice }) => {
  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none" && rect.width > 1 && rect.height > 1;
  };
  const pageText = document.body.innerText || "";
  const matched = pageText.includes("\\u5b9d\\u8d1d\\u63cf\\u8ff0") || pageText.includes("\\u5b9d\\u8d1d\\u56fe\\u7247") || pageText.includes("\\u5546\\u54c1\\u89c4\\u683c");

  const setValue = (el, value) => {
    el.scrollIntoView({ block: "center", inline: "nearest" });
    el.focus();
    if (el.isContentEditable || el.getAttribute("role") === "textbox") {
      document.getSelection()?.selectAllChildren(el);
      document.execCommand("insertText", false, value);
      if ((el.innerText || el.textContent || "").trim() !== String(value).trim()) {
        el.innerText = value;
        el.textContent = value;
      }
    } else {
      const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
      if (setter) setter.call(el, value);
      else el.value = value;
    }
    el.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: value }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    el.dispatchEvent(new KeyboardEvent("keyup", { bubbles: true }));
    el.blur();
  };

  const textOf = (el) => [
    el.getAttribute("placeholder"),
    el.getAttribute("aria-label"),
    el.getAttribute("name"),
    el.closest("label")?.innerText,
    el.parentElement?.innerText,
    el.parentElement?.parentElement?.innerText,
    el.parentElement?.parentElement?.parentElement?.innerText,
  ].filter(Boolean).join(" ");

  const editables = [...document.querySelectorAll("input:not([type='hidden']):not([disabled]), textarea:not([disabled]), [contenteditable='true'], [role='textbox']")].filter(visible);

  let descEl = editables.find((el) => {
    const haystack = textOf(el);
    return (el.tagName === "TEXTAREA" || el.isContentEditable || el.getAttribute("role") === "textbox") &&
      (haystack.includes("\\u63cf\\u8ff0") || haystack.includes("\\u5b9d\\u8d1d") || haystack.includes("\\u54c1\\u724c\\u578b\\u53f7") || haystack.includes("\\u8d27\\u54c1\\u6765\\u6e90") || haystack.includes("0/1500"));
  });
  if (!descEl) descEl = editables.find((el) => el.tagName === "TEXTAREA" || el.isContentEditable || el.getAttribute("role") === "textbox");

  let titleEl = editables.find((el) => {
    const haystack = textOf(el);
    const type = (el.getAttribute("type") || "text").toLowerCase();
    return el.tagName === "INPUT" && type !== "number" && (haystack.includes("\\u6807\\u9898") || haystack.includes("\\u5546\\u54c1\\u540d\\u79f0") || haystack.includes("\\u5b9d\\u8d1d\\u6807\\u9898"));
  });

  const priceCandidates = editables.filter((el) => {
    const haystack = textOf(el);
    const type = (el.getAttribute("type") || "text").toLowerCase();
    const placeholder = el.getAttribute("placeholder") || "";
    return el.tagName === "INPUT" && (type === "number" || placeholder === "0.00" || haystack.includes("\\u4ef7\\u683c") || haystack.includes("\\u552e\\u4ef7") || haystack.includes("\\u539f\\u4ef7"));
  });
  let priceEl = priceCandidates.find((el) => !textOf(el).includes("\\u539f\\u4ef7")) || priceCandidates[0];

  if (titleEl) setValue(titleEl, name);
  if (descEl) setValue(descEl, description);
  if (priceEl && !skipSinglePrice) setValue(priceEl, price);

  return {
    matched,
    title: Boolean(titleEl),
    description: Boolean(descEl),
    price: Boolean(priceEl && !skipSinglePrice),
    editableCount: editables.length,
    descHint: descEl ? textOf(descEl).slice(0, 120) : null,
    priceHint: priceEl ? textOf(priceEl).slice(0, 120) : null,
  };
}
"""
