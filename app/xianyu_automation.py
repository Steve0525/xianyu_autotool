from __future__ import annotations

import hashlib
import os
import re
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
PROFILE_DIR = BASE_DIR / "browser-profile"
DEFAULT_PUBLISH_URL = "https://seller.goofish.com/?site=COMMONPRO#/seller-item/publish"
MAX_XIANYU_IMAGE_BYTES = 5_000_000
TARGET_XIANYU_IMAGE_BYTES = 4_850_000
PUBLISH_IMAGE_DIR = DATA_DIR / "publish-images"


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


def launch_persistent_publish_context(
    playwright: Any,
    profile_dir: Path,
    *,
    attempts: int = 4,
    sleep_fn: Any = time.sleep,
) -> Any:
    """Start the account browser, tolerating a just-released profile lock."""
    last_error: Exception | None = None
    for attempt in range(max(1, attempts)):
        try:
            return playwright.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                headless=False,
                no_viewport=True,
                slow_mo=80,
                args=[
                    "--start-maximized",
                    "--window-size=1920,1200",
                    "--disable-blink-features=AutomationControlled",
                ],
            )
        except Exception as exc:
            last_error = exc
            message = str(exc).lower()
            if "executable doesn't exist" in message or "executable does not exist" in message:
                raise RuntimeError(
                    "Playwright Chromium 尚未安装，请运行：python -m playwright install chromium"
                ) from exc

            profile_busy = any(
                marker in message
                for marker in (
                    "target page, context or browser has been closed",
                    "processsingleton",
                    "singletonlock",
                    "profile appears to be in use",
                    "user data directory is already in use",
                )
            )
            if not profile_busy:
                raise RuntimeError(f"闲鱼发布浏览器启动失败：{exc}") from exc
            if attempt + 1 < max(1, attempts):
                sleep_fn(2 + attempt)

    raise RuntimeError(
        f"目标账号浏览器目录仍被占用或刚关闭尚未释放：{profile_dir}。"
        "请关闭该账号的闲鱼浏览器，等待几秒后重新发布。"
    ) from last_error


def run_xianyu_publish_loop(
    product: dict[str, Any],
    next_product_loader: Any,
    profile_dir: Path | None = None,
    status_callback: Any = None,
    completion_checker: Any = None,
) -> None:
    from playwright.sync_api import sync_playwright

    publish_url = get_publish_url()
    active_profile_dir = profile_dir or PROFILE_DIR
    active_profile_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright:
        context = launch_persistent_publish_context(playwright, active_profile_dir)

        page = context.pages[0] if context.pages else context.new_page()
        page = fill_product_in_context(context, page, product, publish_url)
        verification = report_publish_verification(page, product, status_callback)
        active_product = product if verification.get("ok") else None
        while True:
            try:
                page.wait_for_timeout(1000)
                if active_product:
                    target_item_id = detect_publish_success(page)
                    if target_item_id is not None:
                        if status_callback:
                            status_callback(
                                active_product,
                                "published",
                                {"ok": True, "errors": [], "target_item_id": target_item_id},
                            )
                        active_product = None
                    elif completion_checker and completion_checker(active_product):
                        active_product = None
                if active_product is None:
                    next_product = next_product_loader()
                    if next_product:
                        print(f"received next product task: {next_product.get('id')}", flush=True)
                        page = replace_publish_page(context, page)
                        page = fill_product_in_context(context, page, next_product, publish_url)
                        verification = report_publish_verification(page, next_product, status_callback)
                        active_product = next_product if verification.get("ok") else None
            except Exception:
                return


def replace_publish_page(context: Any, current_page: Any) -> Any:
    """Use a clean document when the queue advances to another product.

    Xianyu's seller workbench is a single-page application. Navigating to the
    same publish URL does not reliably reset its React state, so images and
    specification controls from the previous product can survive while text
    fields are replaced. Creating the next page before closing the old one
    keeps the persistent account context alive and guarantees a fresh form.
    """
    fresh_page = context.new_page()
    try:
        current_page.close()
    except Exception as exc:
        print(f"previous publish page close skipped: {type(exc).__name__}: {exc}", flush=True)
    print("opened a fresh publish page for the next queued product", flush=True)
    return fresh_page


def get_publish_url() -> str:
    return (
        os.getenv("XIANYU_PUBLISH_URL")
        or os.getenv("XIANUY_PUBLISH_URL")
        or DEFAULT_PUBLISH_URL
    )


def detect_publish_success(page: Any) -> str | None:
    try:
        result = page.evaluate(
            r"""
            () => {
              const text = (document.body?.innerText || '').replace(/\s+/g, ' ');
              const success = /发布成功|商品发布成功|已成功发布/.test(text);
              const match = (location.href + ' ' + text).match(/(?:item\?id=|商品ID\s*)(\d{10,})/);
              if (!success && location.href.includes('seller-item/publish')) return null;
              return match ? match[1] : (success ? '' : null);
            }
            """
        )
        return result if result is not None else None
    except Exception:
        return None


def build_image_files(product: dict[str, Any]) -> list[str]:
    draft = product.get("publish_draft") or {}
    if draft.get("images"):
        return [
            prepare_xianyu_image_file(BASE_DIR / image["path"].lstrip("/"))
            for image in draft.get("images", [])
            if image.get("path") and (BASE_DIR / image["path"].lstrip("/")).exists()
        ]
    return [
        prepare_xianyu_image_file(BASE_DIR / path.lstrip("/"))
        for path in product.get("image_paths", [])
        if not is_local_cover_only_image(str(path or ""))
        and (BASE_DIR / path.lstrip("/")).exists()
    ]


def build_sku_image_files(product: dict[str, Any]) -> list[str]:
    draft = product.get("publish_draft") or {}
    if draft.get("sku_items"):
        paths = []
        for sku in draft.get("sku_items", []):
            path = str(sku.get("image_path") or "").strip()
            if not path:
                paths.append("")
                continue
            resolved = BASE_DIR / path.lstrip("/")
            paths.append(prepare_xianyu_image_file(resolved) if resolved.exists() else "")
        return paths

    paths = []
    fallback = next(
        (
            str(path or "").strip()
            for path in product.get("image_paths", []) or []
            if str(path or "").strip()
            and not is_local_cover_only_image(str(path or ""))
        ),
        "",
    )
    for sku in product.get("skus") or []:
        path = str(sku.get("image_path") or fallback or "").strip()
        if not path:
            paths.append("")
            continue
        resolved = BASE_DIR / path.lstrip("/")
        paths.append(prepare_xianyu_image_file(resolved) if resolved.exists() else "")
    return paths


def is_local_cover_only_image(path: str) -> bool:
    filename = Path(str(path or "")).name
    return filename.startswith("activity-batch-") and filename.endswith("-overview.jpg")


def prepare_xianyu_image_file(path: Path) -> str:
    resolved = path.resolve()
    try:
        if resolved.stat().st_size <= MAX_XIANYU_IMAGE_BYTES:
            return str(resolved)
    except OSError:
        return str(resolved)

    PUBLISH_IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha1(
        f"hq-v2|{resolved}|{resolved.stat().st_mtime_ns}|{resolved.stat().st_size}".encode("utf-8")
    ).hexdigest()[:16]
    target = PUBLISH_IMAGE_DIR / f"{resolved.stem}-{digest}.jpg"
    if target.exists() and target.stat().st_size <= MAX_XIANYU_IMAGE_BYTES:
        return str(target.resolve())

    with Image.open(resolved) as opened:
        image = ImageOps.exif_transpose(opened)
        if image.mode in {"RGBA", "LA"} or (image.mode == "P" and "transparency" in image.info):
            canvas = Image.new("RGB", image.size, "white")
            rgba = image.convert("RGBA")
            canvas.paste(rgba, mask=rgba.getchannel("A"))
            image = canvas
        else:
            image = image.convert("RGB")

        original_image = image
        for max_side_limit in (None, 4200, 3600, 3200, 2800, 2400):
            working = original_image
            if max_side_limit is not None and max(working.size) > max_side_limit:
                scale = max_side_limit / max(working.size)
                working = working.resize(
                    (max(1, int(working.width * scale)), max(1, int(working.height * scale))),
                    Image.Resampling.LANCZOS,
                )
            for quality in (96, 94, 92, 90, 88, 86, 84, 82, 80):
                working.save(
                    target,
                    format="JPEG",
                    quality=quality,
                    optimize=True,
                    progressive=True,
                    subsampling=0,
                )
                if target.stat().st_size <= TARGET_XIANYU_IMAGE_BYTES:
                    print(
                        f"compressed image for xianyu: {resolved.name} "
                        f"{resolved.stat().st_size} -> {target.stat().st_size}, "
                        f"size={working.width}x{working.height}, quality={quality}",
                        flush=True,
                    )
                    return str(target.resolve())

        working = original_image
        for max_side_limit in (2200, 2000, 1800):
            if max(working.size) > max_side_limit:
                scale = max_side_limit / max(image.size)
                working = original_image.resize(
                    (max(1, int(original_image.width * scale)), max(1, int(original_image.height * scale))),
                    Image.Resampling.LANCZOS,
                )
            for quality in (78, 74, 70):
                working.save(
                    target,
                    format="JPEG",
                    quality=quality,
                    optimize=True,
                    progressive=True,
                    subsampling=0,
                )
                if target.stat().st_size <= TARGET_XIANYU_IMAGE_BYTES:
                    print(
                        f"compressed image for xianyu: {resolved.name} "
                        f"{resolved.stat().st_size} -> {target.stat().st_size}, "
                        f"size={working.width}x{working.height}, quality={quality}",
                        flush=True,
                    )
                    return str(target.resolve())

    print(
        f"compressed image is still large but will be tried: {resolved.name} -> {target.stat().st_size}",
        flush=True,
    )
    return str(target.resolve())


def fill_product_in_context(context: Any, page: Any, product: dict[str, Any], publish_url: str) -> Any:
    image_files = build_image_files(product)
    draft = product.get("publish_draft") or {}
    log_publish_plan(product)
    page.goto(publish_url, wait_until="domcontentloaded")
    page.wait_for_timeout(2500)
    if not pass_login_gate_if_needed(page, publish_url):
        print("login gate still active; skip fill until login is completed", flush=True)
        product["_fill_result"] = {"login": False}
        dump_editable_debug(page)
        return page

    print(f"opened url: {page.url}", flush=True)
    if is_publish_page(page.url):
        print("publish page opened directly; skip publish entry click", flush=True)
    else:
        page = maybe_open_publish_entry(context, page)
    print(f"active page url after publish entry: {page.url}", flush=True)
    wait_for_publish_form(page)
    desired_category = draft.get("category") or "其他闲置"
    initial_category_ok = select_publish_category(page, desired_category)
    print(f"initial category selected: {initial_category_ok}", flush=True)
    settings_ok = apply_publish_settings(page, draft.get("shipping_settings") or {})
    print(f"publish settings applied: {settings_ok}", flush=True)

    try:
        specific = fill_goofish_publish_form(page, product, image_files)
    except PublishFormLostError as exc:
        print(f"publish form lost; stop filling safely: {exc}", flush=True)
        product["_fill_result"] = {
            "login": True,
            "title": False,
            "price": False,
            "description": False,
            "images": False,
            "sku_specs": False,
            "category": bool(initial_category_ok),
            "settings": bool(settings_ok),
            "page_stable": False,
            "fatal_error": str(exc),
        }
        dump_editable_debug(page)
        return page
    if specific.get("matched"):
        title_ok = specific["title"]
        price_ok = specific["price"]
        desc_ok = specific["description"]
        image_ok = specific["images"]
        sku_ok = specific["sku_specs"]
    else:
        multi_sku = bool(draft.get("is_multi_sku")) or len([sku for sku in product.get("skus", []) if str(sku.get("sku_name") or "").strip()]) > 1
        title_ok = fill_field(page, "title", build_title(product))
        price_ok = False if multi_sku else fill_field(page, "price", build_single_price(product))
        desc_ok = fill_field(page, "description", build_description(product))
        image_ok = upload_images(page, image_files)
        sku_ok = fill_sku_specs(page, product)
        price_ok = price_ok or sku_ok

    # Xianyu may asynchronously classify the item again after description,
    # images, or specifications are filled.  A category selected immediately
    # after opening the page can therefore be overwritten by e.g. 游戏动漫徽章.
    # Wait for that recommendation, force the web-supported category, then
    # wait and verify once more before allowing manual review.
    category_ok = stabilize_publish_category(page, desired_category)
    print(f"final category confirmed: {category_ok}", flush=True)
    repair_result = repair_publish_media_and_description(
        page,
        product,
        image_files,
        description_ok=bool(desc_ok),
        images_ok=bool(image_ok),
    )
    desc_ok = repair_result["description"]
    image_ok = repair_result["images"]

    print(
        f"fill result: title={title_ok}, price={price_ok}, description={desc_ok}, images={image_ok}, sku_specs={sku_ok}",
        flush=True,
    )
    product["_fill_result"] = {
        "login": True,
        "title": bool(title_ok),
        "price": bool(price_ok),
        "description": bool(desc_ok),
        "images": bool(image_ok),
        "sku_specs": bool(sku_ok),
        "category": bool(category_ok),
        "settings": bool(settings_ok),
        "page_stable": True,
    }
    dump_editable_debug(page)
    return page


def apply_publish_settings(page: Any, settings: dict[str, Any]) -> bool:
    if not settings:
        return True
    ok = True
    mode = str(settings.get("mode") or "").strip()
    if mode and mode != "默认发货方式":
        try:
            locator = page.get_by_text(mode, exact=True)
            if locator.count() == 1:
                locator.click(timeout=1500)
            else:
                ok = False
        except Exception:
            ok = False
    for service in settings.get("service_options") or []:
        service_name = str(service or "").strip().split("\n", 1)[0]
        if not service_name:
            continue
        try:
            label = page.get_by_text(service_name, exact=True)
            if label.count() != 1:
                ok = False
                continue
            container = label.locator("xpath=..")
            switch = container.get_by_role("switch")
            if switch.count() == 1 and switch.get_attribute("aria-checked") != "true":
                switch.click(timeout=1500)
        except Exception:
            ok = False
    return ok


def repair_publish_media_and_description(
    page: Any,
    product: dict[str, Any],
    image_files: list[str],
    *,
    description_ok: bool,
    images_ok: bool,
) -> dict[str, bool]:
    expected_description = build_description(product).strip()
    if expected_description:
        probe = " ".join(expected_description.split())[:40]
        actual_description = read_publish_description(page, expected_description)
        expected_breaks = expected_description.count("\n")
        line_breaks_ok = not expected_breaks or actual_description.count("\n") >= expected_breaks
        if not description_ok or not page_body_contains(page, probe) or not line_breaks_ok:
            print("description missing after async page updates; refilling", flush=True)
            description_ok = fill_description_for_publish_page(page, expected_description)
            page.wait_for_timeout(500)

    expected_image_count = len(image_files)
    if expected_image_count:
        image_count = count_uploaded_item_images(page)
        empty_main_slot = has_empty_main_image_slot(page)
        if not images_ok or empty_main_slot or image_count < min(expected_image_count, 1):
            print(
                f"product images missing after async page updates; reuploading "
                f"observed={image_count}, expected={expected_image_count}, empty_slot={empty_main_slot}",
                flush=True,
            )
            images_ok = upload_images(page, image_files)
            page.wait_for_timeout(1500)
            image_count = count_uploaded_item_images(page)
            empty_main_slot = has_empty_main_image_slot(page)
        images_ok = bool(images_ok and not empty_main_slot and image_count >= min(expected_image_count, 1))

    return {"description": bool(description_ok), "images": bool(images_ok)}


def page_body_contains(page: Any, text: str) -> bool:
    if not text:
        return True
    try:
        body = page.evaluate("(document.body?.innerText || '').replace(/\\s+/g, ' ').trim()")
        return text in str(body or "")
    except Exception:
        return False


def read_publish_description(page: Any, expected: str = "") -> str:
    probe = str(expected or "").strip().split("\n", 1)[0][:20]
    fallback = ""
    for frame in getattr(page, "frames", []):
        for selector in ("[contenteditable='true']", "[role='textbox']", "textarea"):
            try:
                locators = frame.locator(selector)
                for index in range(locators.count()):
                    locator = locators.nth(index)
                    if not locator.is_visible(timeout=300):
                        continue
                    value = read_locator_text(locator)
                    if not fallback and value:
                        fallback = value
                    if probe and probe in value:
                        return value
            except Exception:
                continue
    return fallback


def count_uploaded_item_images(page: Any) -> int:
    try:
        return int(
            page.evaluate(
                r"""
                () => Array.from(document.images)
                  .filter((img) => /xy_item|mtopupload|blob:|alicdn/.test(img.currentSrc || img.src || ''))
                  .length
                """
            )
            or 0
        )
    except Exception:
        return 0


def has_empty_main_image_slot(page: Any) -> bool:
    try:
        body = page.evaluate("(document.body?.innerText || '').replace(/\\s+/g, ' ').trim()")
    except Exception:
        return False
    text = str(body or "")
    return "宝贝图片" in text and ("添加首图" in text or "+ 添加首图" in text)


def report_publish_verification(page: Any, product: dict[str, Any], status_callback: Any) -> dict[str, Any]:
    verification = verify_filled_product(page, product)
    status = "needs_review" if not verification["errors"] else "failed"
    if status_callback:
        status_callback(product, status, verification)
    return verification


def verify_filled_product(page: Any, product: dict[str, Any]) -> dict[str, Any]:
    draft = product.get("publish_draft") or {}
    fill_result = product.get("_fill_result") or {}
    errors: list[str] = []
    if not fill_result.get("login"):
        return {"ok": False, "errors": ["目标账号尚未完成登录"], "observed": {}}
    if fill_result.get("fatal_error") and fill_result.get("page_stable") is not False:
        return {
            "ok": False,
            "errors": [str(fill_result["fatal_error"])],
            "fill_result": fill_result,
            "observed": {},
        }
    if fill_result.get("page_stable") is False:
        return {
            "ok": False,
            "errors": [str(fill_result.get("fatal_error") or "闲鱼发布页面在填写过程中变为空白")],
            "fill_result": fill_result,
            "observed": {},
        }

    observed = page.evaluate(
        r"""
        () => ({
          bodyText: (document.body?.innerText || '').replace(/\s+/g, ' ').trim(),
          inputValues: Array.from(document.querySelectorAll('input')).map((input) => input.value).filter(Boolean),
          uploadedFiles: Array.from(document.querySelectorAll('input[type="file"]'))
            .reduce((total, input) => total + (input.files?.length || 0), 0),
          itemImageCount: Array.from(document.images)
            .filter((img) => /xy_item|mtopupload|blob:/.test(img.currentSrc || img.src || '')).length,
        })
        """
    )
    body = str(observed.get("bodyText") or "")
    expected_title = build_title(product).strip()
    expected_description = build_description(product).strip()
    if expected_title and expected_title[:20] not in body:
        errors.append("标题回填校验失败")
    description_probe = " ".join(expected_description.split())[:40]
    if description_probe and description_probe not in body:
        errors.append("文案回填校验失败")
    actual_description = read_publish_description(page, expected_description)
    expected_line_breaks = expected_description.count("\n")
    actual_line_breaks = actual_description.count("\n")
    if expected_line_breaks and actual_line_breaks < expected_line_breaks:
        errors.append("文案换行回填校验失败")
    if draft.get("images") and not fill_result.get("images"):
        errors.append("图片回填校验失败")
    if fill_result.get("category") is False:
        errors.append("分类回填校验失败：必须保持为其他闲置")

    sku_items = draft.get("sku_items") or []
    if len(sku_items) > 1:
        if not fill_result.get("sku_specs"):
            errors.append("多规格回填校验失败")
        for sku in sku_items:
            name = str(sku.get("name") or "").strip()
            if name and name not in body:
                errors.append(f"规格未出现在页面：{name}")
                break
    elif sku_items and not fill_result.get("price"):
        errors.append("价格回填校验失败")

    return {
        "ok": not errors,
        "errors": errors,
        "fill_result": fill_result,
        "observed": {
            "uploaded_files": observed.get("uploadedFiles", 0),
            "item_image_count": observed.get("itemImageCount", 0),
            "input_value_count": len(observed.get("inputValues") or []),
            "description_line_breaks": actual_line_breaks,
        },
    }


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
        body_text = page.locator("body").inner_text(timeout=1500)
    except Exception:
        return False
    if any(marker in body_text for marker in GOOFISH_FORM_MARKERS):
        return True
    if is_publish_page(page.url) and not any(marker in body_text for marker in LOGIN_PAGE_MARKERS):
        return count_editables(page) > 0 and any(marker in body_text for marker in ("添加规格类型", "发货设置", "服务", "0/1500"))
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
    draft = product.get("publish_draft") or {}
    if draft.get("description"):
        return str(draft["description"]).strip()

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
    draft = product.get("publish_draft") or {}
    if draft.get("description"):
        first_line = str(draft["description"]).strip().splitlines()[0].strip()
        if first_line:
            return first_line

    return str(
        product.get("manual_title")
        or product.get("xianyu_title")
        or product.get("name")
        or ""
    ).strip()


def build_single_price(product: dict[str, Any]) -> str:
    draft = product.get("publish_draft") or {}
    sku_items = draft.get("sku_items") or []
    if sku_items:
        return str(sku_items[0].get("price") or "")
    return str(product.get("price") or "")


def fill_goofish_publish_form(page: Any, product: dict[str, Any], image_files: list[str]) -> dict[str, bool]:
    result = None
    draft = product.get("publish_draft") or {}
    multi_sku = bool(draft.get("is_multi_sku")) or len([sku for sku in product.get("skus", []) if str(sku.get("sku_name") or "").strip()]) > 1
    args = {
        "name": build_title(product),
        "description": build_description(product),
        "price": build_single_price(product),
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

    # Xianyu uses a rich contenteditable editor. A JavaScript value assignment
    # can retain ``\n`` in memory while the editor renders it as one paragraph,
    # so always finish the description with real keyboard line breaks.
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
    category_control_seen = False
    for frame in page.frames:
        try:
            current = frame.evaluate(CATEGORY_CURRENT_SCRIPT)
            if current and current.get("selected") == category_name:
                return True
            if current and current.get("hasControl"):
                category_control_seen = True
        except Exception:
            pass

    for attempt in range(3):
        try:
            point = page.evaluate(CATEGORY_TRIGGER_POINT_SCRIPT)
            if not point:
                continue
            print(f"category trigger point: {point}", flush=True)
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
    if category_name == "其他闲置" and not category_control_seen and is_publish_form_visible(page):
        print("category control is not exposed; use Xianyu fixed default: 其他闲置", flush=True)
        return True
    return False


def read_publish_category(page: Any) -> dict[str, Any]:
    state = {"selected": "", "hasControl": False, "unsupportedWarning": False}
    for frame in page.frames:
        try:
            current = frame.evaluate(CATEGORY_CURRENT_SCRIPT)
            if not current:
                continue
            if current.get("hasControl"):
                state["hasControl"] = True
            if current.get("unsupportedWarning"):
                state["unsupportedWarning"] = True
            if current.get("selected"):
                state["selected"] = str(current["selected"]).strip()
                return state
        except Exception:
            continue
    return state


def stabilize_publish_category(
    page: Any,
    category_name: str = "其他闲置",
    *,
    recommendation_wait_ms: int = 3000,
    verification_wait_ms: int = 2500,
    attempts: int = 3,
) -> bool:
    page.wait_for_timeout(recommendation_wait_ms)
    for attempt in range(max(1, attempts)):
        before = read_publish_category(page)
        print(f"category recheck {attempt + 1}: {before}", flush=True)
        if before.get("selected") != category_name:
            if not select_publish_category(page, category_name):
                page.wait_for_timeout(verification_wait_ms)
                continue

        page.wait_for_timeout(verification_wait_ms)
        after = read_publish_category(page)
        print(f"category verification {attempt + 1}: {after}", flush=True)
        if after.get("selected") == category_name:
            return True
        if (
            category_name == "其他闲置"
            and not after.get("unsupportedWarning")
            and after.get("selected") in {"", category_name}
            and is_publish_form_visible(page)
        ):
            return True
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
    if category_name == "其他闲置" and click_last_category_option(page, category_name):
        return True
    return False


def click_last_category_option(page: Any, category_name: str) -> bool:
    scrolled = False
    for frame in page.frames:
        try:
            result = frame.evaluate(CATEGORY_SCROLL_BOTTOM_SCRIPT)
            if result and result.get("scrolled"):
                scrolled = True
                print(f"category dropdown scrolled to bottom: {result}", flush=True)
        except Exception as exc:
            print(f"category dropdown scroll skipped: {type(exc).__name__}: {exc}", flush=True)
    if not scrolled:
        return False
    page.wait_for_timeout(700)
    for frame in page.frames:
        try:
            result = frame.evaluate(CATEGORY_LAST_OPTION_CLICK_SCRIPT, {"categoryName": category_name})
            if result and result.get("clicked"):
                print(f"last category option clicked: {result}", flush=True)
                return True
            print(f"last category option rejected: {result}", flush=True)
        except Exception as exc:
            print(f"last category option click skipped: {type(exc).__name__}: {exc}", flush=True)
    return False


def fill_description_for_publish_page(page: Any, value: str) -> bool:
    if fill_multiline_description(page, value):
        return True
    if fill_contenteditable_fallback(page, value):
        return True
    return fill_by_dom_index(page, value, "description")


def fill_multiline_description(page: Any, value: str) -> bool:
    normalized = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    selectors = [
        "[contenteditable='true']",
        "[role='textbox']",
        "textarea",
    ]
    for frame in page.frames:
        for selector in selectors:
            try:
                locators = frame.locator(selector)
                for index in range(locators.count()):
                    locator = locators.nth(index)
                    if not locator.is_visible(timeout=400):
                        continue
                    tag = str(locator.evaluate("el => el.tagName") or "").upper()
                    if tag == "TEXTAREA":
                        locator.fill(normalized, timeout=3000)
                    else:
                        locator.click(timeout=1500)
                        locator.press("Control+A", timeout=800)
                        locator.press("Backspace", timeout=800)
                        for line_index, line in enumerate(lines):
                            if line:
                                locator.type(line, delay=8, timeout=5000)
                            if line_index + 1 < len(lines):
                                locator.press("Shift+Enter", timeout=800)
                        locator.blur(timeout=800)
                    actual = read_locator_text(locator)
                    expected_lines = [line.strip() for line in normalized.split("\n") if line.strip()]
                    if all(line in actual for line in expected_lines) and (
                        len(expected_lines) <= 1 or "\n" in actual
                    ):
                        print(
                            f"description filled with preserved line breaks: {max(0, len(lines) - 1)}",
                            flush=True,
                        )
                        return True
            except Exception as exc:
                print(f"multiline description fill skipped: {type(exc).__name__}: {exc}", flush=True)
    return False


def read_locator_text(locator: Any) -> str:
    try:
        tag = str(locator.evaluate("el => el.tagName") or "").upper()
        if tag in {"INPUT", "TEXTAREA"}:
            return str(locator.input_value(timeout=500) or "")
        return str(locator.inner_text(timeout=500) or "")
    except Exception:
        return ""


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
    draft = product.get("publish_draft") or {}
    if draft.get("sku_items"):
        sku_items = [
            {
                "name": str(sku.get("name") or "").strip(),
                "price": str(sku.get("price") or ""),
                "stock": str(sku.get("stock") or 0),
                "image": sku_image_files[index] if index < len(sku_image_files) else "",
                "specValues": [
                    {"name": name, "value": value}
                    for name, value in (sku.get("spec_values") or {}).items()
                ],
            }
            for index, sku in enumerate(draft.get("sku_items") or [])
            if str(sku.get("name") or "").strip()
        ]
    else:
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
    spec_value_images = build_spec_value_image_files(spec_groups, sku_items)

    print(
        "sku automation plan: "
        f"groups={[(group['name'], len(group['values'])) for group in spec_groups]}, "
        f"sku_count={len(sku_items)}, spec_value_images={len([path for path in spec_value_images if path])}",
        flush=True,
    )

    for index, group in enumerate(spec_groups):
        require_publish_form(page, f"创建规格组“{group['name']}”之前")
        click_sku_spec_entry(page)
        page.wait_for_timeout(900)
        require_publish_form(page, f"打开规格组“{group['name']}”之后")
        if not choose_sku_spec_type(page, group["name"]):
            print(f"sku spec type not created: {group['name']}", flush=True)
            return False
        # The custom-type flow has already committed the selection with Enter.
        # Sending Escape here can cancel the newly-created specification row on
        # the current seller workbench, leaving the page with no value inputs.
        if not wait_for_sku_value_input(page, group["name"], timeout_ms=15000):
            capture_publish_debug(page, f"sku-value-input-missing-{group['name']}")
            print(f"sku value input did not appear for group: {group['name']}", flush=True)
            return False
        if not fill_sku_values_with_keyboard(page, group["values"]):
            capture_publish_debug(page, f"sku-value-fill-failed-{group['name']}")
            print(f"sku spec values not fully filled for group: {group['name']}", flush=True)
            return False
        verify_result = verify_sku_values(page, group["values"])
        print(f"sku value verify for {group['name']}: {verify_result}", flush=True)
        page.wait_for_timeout(700)

    if any(spec_value_images):
        enable_sku_value_images(page)
        page.wait_for_timeout(700)
    upload_sku_value_images(page, spec_value_images)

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


def log_publish_plan(product: dict[str, Any]) -> None:
    draft = product.get("publish_draft") or {}
    spec_groups = draft.get("spec_groups") or build_publish_spec_groups(product)
    sku_items = draft.get("sku_items") or []
    print(
        "publish plan: "
        f"product_id={product.get('id')}, "
        f"images={len(draft.get('images') or product.get('image_paths') or [])}, "
        f"description_len={len(str(draft.get('description') or ''))}, "
        f"category={draft.get('category') or '其他闲置'}, "
        f"spec_groups={[(group.get('name'), len(group.get('values') or [])) for group in spec_groups]}, "
        f"sku_count={len(sku_items)}",
        flush=True,
    )


def build_spec_value_image_files(
    spec_groups: list[dict[str, Any]],
    sku_items: list[dict[str, Any]],
) -> list[str]:
    if not spec_groups:
        return []
    image_group = spec_groups[0]
    image_group_name = image_group["name"]
    image_files = []
    for value in image_group["values"]:
        value_text = str(value.get("name") if isinstance(value, dict) else value).strip()
        image_path = ""
        for sku in sku_items:
            spec_values = sku.get("specValues") or []
            matched = any(
                str(item.get("name") or "").strip() == image_group_name
                and str(item.get("value") or "").strip() == value_text
                for item in spec_values
            )
            if matched and sku.get("image"):
                image_path = str(sku["image"])
                break
        image_files.append(image_path)
    return image_files


def build_publish_spec_groups(product: dict[str, Any]) -> list[dict[str, Any]]:
    draft = product.get("publish_draft") or {}
    if draft.get("spec_groups"):
        return [
            {
                "name": str(group.get("name") or "").strip(),
                "values": [
                    str(value or "").strip()
                    for value in group.get("values", [])
                    if str(value or "").strip()
                ],
            }
            for group in draft.get("spec_groups", [])
            if str(group.get("name") or "").strip()
        ]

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
                if click_sku_spec_type_option(page, spec_type):
                    page.wait_for_timeout(600)
                    if not wait_for_sku_value_input(page, spec_type, timeout_ms=2500):
                        continue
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
                page.wait_for_timeout(600)
                if wait_for_sku_value_input(page, spec_type, timeout_ms=2500):
                    print(f"sku spec type selected by script: {result}", flush=True)
                    return True
                print(f"sku spec type script did not create value input: {result}", flush=True)
                continue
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
        if click_sku_spec_type_option(page, spec_type):
            page.wait_for_timeout(600)
            return wait_for_sku_value_input(page, spec_type, timeout_ms=2500)
        if not click_custom_spec_type_option(page):
            print(f"custom spec type link not found after opening selector: {spec_type}", flush=True)
            return False
        page.wait_for_timeout(500)
        if fill_active_or_custom_input(page, spec_type):
            # The selector is React controlled.  Setting the DOM value alone is
            # not enough on every layout; a real Enter key commits the custom
            # type and creates the following specification-value input.
            page.keyboard.press("Enter")
            page.wait_for_timeout(800)
            if wait_for_sku_value_input(page, spec_type, timeout_ms=3500):
                return True
            # Some versions render the typed value as an option after Enter.
            # Click only inside the open selector popup, never arbitrary body
            # text ("商品" commonly appears elsewhere on the page).
            if click_sku_spec_type_option(page, spec_type):
                page.wait_for_timeout(700)
                return wait_for_sku_value_input(page, spec_type, timeout_ms=2500)
            return False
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
    try:
        focused = page.locator(":focus")
        if focused.count() and focused.first.is_visible(timeout=300):
            tag = (focused.first.evaluate("el => el.tagName") or "").upper()
            if tag in {"INPUT", "TEXTAREA"}:
                focused.first.fill(spec_type, timeout=1500)
                print(f"custom spec type filled by focused input: {spec_type}", flush=True)
                return True
    except Exception as exc:
        print(f"custom spec type focused fill skipped: {type(exc).__name__}: {exc}", flush=True)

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
    for selector in ["input[role='combobox']", "input[type='search']", "input[type='text']"]:
        try:
            locators = page.locator(selector)
            for index in range(locators.count()):
                value = (locators.nth(index).input_value(timeout=300) or "").strip()
                placeholder = locators.nth(index).get_attribute("placeholder") or ""
                if value == spec_type and "规格类型" in placeholder:
                    return True
        except Exception:
            continue
    return wait_for_sku_value_input(page, spec_type, timeout_ms=500)


def click_sku_spec_type_option(page: Any, spec_type: str) -> bool:
    """Click an exact option only inside a visible selector popup.

    A page-wide exact-text lookup is unsafe for short names such as ``商品``:
    it can click a navigation label and falsely report that the spec was made.
    """
    popup_selectors = [
        ".ant-select-dropdown:visible",
        "[role='listbox']:visible",
        "[class*='select-dropdown']:visible",
        "[class*='dropdown']:visible",
    ]
    for selector in popup_selectors:
        try:
            popups = page.locator(selector)
            for index in range(popups.count() - 1, -1, -1):
                popup = popups.nth(index)
                if not popup.is_visible(timeout=300):
                    continue
                option = popup.get_by_text(spec_type, exact=True).last
                if option.count() and option.is_visible(timeout=300):
                    option.click(timeout=1000)
                    print(f"clicked sku spec type option in popup: {spec_type}", flush=True)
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
        for attempt in range(4):
            if fill_next_sku_value_input(page, value):
                filled += 1
                page.wait_for_timeout(350)
                break
            if attempt < 3:
                page.wait_for_timeout(750)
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
                locator.fill(value, timeout=1500)
                locator.press("Enter", timeout=500)
                locator.blur(timeout=500)
                print(f"sku value filled: {value}", flush=True)
                return True
        except Exception as exc:
            print(f"sku value ui fill skipped: {type(exc).__name__}: {exc}", flush=True)
    return False


def dismiss_sku_selector_overlay(page: Any) -> None:
    """Close the Ant Design selector popup before filling spec values."""
    try:
        page.keyboard.press("Escape")
        page.wait_for_timeout(250)
        page.keyboard.press("Escape")
        page.wait_for_timeout(250)
    except Exception as exc:
        print(f"sku selector overlay dismiss skipped: {type(exc).__name__}: {exc}", flush=True)


def enable_sku_value_images(page: Any) -> bool:
    for frame in page.frames:
        try:
            result = frame.evaluate(SKU_IMAGE_SUPPORT_SCRIPT)
            if result and result.get("enabled"):
                print(f"sku image support enabled: {result}", flush=True)
                return True
            print(f"sku image support not enabled: {result}", flush=True)
        except Exception as exc:
            print(f"sku image support script skipped: {type(exc).__name__}: {exc}", flush=True)
    # Do not click a broad "添加图片" text fallback: on some Xianyu layouts it
    # belongs to another component and can unmount the publish form.
    for text in ["支持添加图片"]:
        try:
            label = page.get_by_text(text, exact=True).last
            if not label.count() or not label.is_visible(timeout=500):
                continue
            container = label.locator("xpath=..")
            switch = container.get_by_role("switch")
            if switch.count() == 1:
                if switch.get_attribute("aria-checked") != "true":
                    switch.click(timeout=1200)
                print(f"sku image support clicked safely: {text}", flush=True)
                return True
        except Exception as exc:
            print(f"sku image support text click skipped: {type(exc).__name__}: {exc}", flush=True)
    print("sku image support unavailable; continue without spec-value images", flush=True)
    return False


class PublishFormLostError(RuntimeError):
    pass


def require_publish_form(page: Any, step: str) -> None:
    for _ in range(24):
        if is_publish_form_visible(page) and count_editables(page) > 0:
            return
        page.wait_for_timeout(500)
    raise PublishFormLostError(f"闲鱼发布页面在{step}变为空白，已停止自动填写")


def wait_for_sku_value_input(page: Any, spec_type: str, timeout_ms: int = 5000) -> bool:
    elapsed = 0
    while elapsed < timeout_ms:
        if not is_publish_form_visible(page) or count_editables(page) == 0:
            page.wait_for_timeout(250)
            elapsed += 250
            continue
        try:
            locators = page.locator("input:not([type='hidden']):not([disabled])")
            for index in range(locators.count()):
                locator = locators.nth(index)
                if not locator.is_visible(timeout=200):
                    continue
                placeholder = locator.get_attribute("placeholder") or ""
                if is_sku_value_placeholder(placeholder, spec_type):
                    return True
        except Exception:
            pass
        page.wait_for_timeout(250)
        elapsed += 250
    return False


def is_sku_value_placeholder(placeholder: str, spec_type: str) -> bool:
    text = str(placeholder or "").strip()
    if not text or any(token in text for token in ["规格类型", "属性名", "价格", "原价", "库存"]):
        return False
    if spec_type and f"具体的{spec_type}" in text:
        return True
    return "规格值" in text or ("请输入具体" in text and "类型" not in text)


def verify_sku_values(page: Any, values: list[Any]) -> dict[str, Any]:
    expected = [
        str(item.get("name") if isinstance(item, dict) else item).strip()
        for item in values
        if str(item.get("name") if isinstance(item, dict) else item).strip()
    ]
    for frame in page.frames:
        try:
            result = frame.evaluate(SKU_VALUE_VERIFY_SCRIPT, {"values": expected})
            if result and result.get("foundCount", 0) >= len(expected):
                return result
        except Exception as exc:
            print(f"sku value verify skipped: {type(exc).__name__}: {exc}", flush=True)
    return {"foundCount": 0, "expectedCount": len(expected), "missing": expected}


def upload_sku_value_images(page: Any, image_files: list[str]) -> bool:
    files = [path for path in image_files if path]
    if not files:
        return False

    uploaded = 0
    uploaded_indexes: set[int] = set()
    for frame in page.frames:
        for index, image_path in enumerate(image_files):
            if not image_path:
                continue
            for attempt in range(3):
                try:
                    inputs = frame.locator("input[type='file']")
                    count = inputs.count()
                    # The first input belongs to the main product uploader.
                    start_index = 1 if count > 1 else 0
                    target_index = start_index + index
                    if target_index >= count:
                        break
                    inputs.nth(target_index).set_input_files(image_path, timeout=6000)
                    uploaded += 1
                    uploaded_indexes.add(index)
                    page.wait_for_timeout(250)
                    break
                except Exception as exc:
                    if attempt == 2:
                        print(
                            f"sku image file input skipped for {index}: {type(exc).__name__}: {exc}",
                            flush=True,
                        )
                    else:
                        page.wait_for_timeout(500)
        if uploaded:
            print(f"sku value images uploaded by file inputs: {uploaded}/{len(files)}", flush=True)
        if uploaded >= len(files):
            return True

    for index, image_path in enumerate(image_files):
        if not image_path or index in uploaded_indexes:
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


def capture_publish_debug(page: Any, label: str) -> None:
    """Persist one failure-state screenshot without interrupting the worker."""
    diagnostic_dir = DATA_DIR / "publish-diagnostics"
    diagnostic_dir.mkdir(parents=True, exist_ok=True)
    safe_label = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_-]+", "-", label).strip("-") or "state"
    target = diagnostic_dir / f"{int(time.time() * 1000)}-{safe_label}.png"
    try:
        page.screenshot(path=str(target), full_page=False, timeout=5000)
        print(f"publish diagnostic screenshot: {target}", flush=True)
    except Exception as exc:
        print(f"publish diagnostic screenshot skipped: {type(exc).__name__}: {exc}", flush=True)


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
  const bodyText = document.body?.innerText || "";
  const unsupportedWarning = bodyText.includes("网页版暂不支持发布此分类");
  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none" && rect.width > 1 && rect.height > 1;
  };
  const labels = [...document.querySelectorAll("label, div, span, p")]
    .filter(visible)
    .map((el) => ({ el, text: (el.innerText || el.textContent || "").trim(), rect: el.getBoundingClientRect() }))
    .filter((item) => ["分类", "分类*", "分类 *"].includes(item.text))
    .sort((a, b) => a.rect.width * a.rect.height - b.rect.width * b.rect.height);
  const label = labels[0];
  const controls = [...document.querySelectorAll(".ant-select, .ant-select-selector, select, [role='combobox']")]
    .filter(visible)
    .map((el) => {
      const wrap = el.closest(".ant-select") || el;
      const rect = wrap.getBoundingClientRect();
      const selection = wrap.querySelector(".ant-select-selection-item, [class*='selection-item'], option:checked");
      const selected = (
        selection?.getAttribute("title") || selection?.innerText || selection?.textContent ||
        (el.tagName === "SELECT" ? el.options?.[el.selectedIndex]?.text : "") || ""
      ).trim();
      let score = 0;
      if (label && rect.top >= label.rect.top - 10 && rect.top - label.rect.top < 180) score += 30;
      if (/游戏动漫|其他闲置/.test(selected)) score += 20;
      if (/规格类型|商品类型/.test((wrap.innerText || "") + " " + selected)) score -= 40;
      return { selected, score, top: rect.top };
    })
    .filter((item) => item.score > 0)
    .sort((a, b) => b.score - a.score || a.top - b.top);
  const control = controls[0];
  if (control) return { selected: control.selected, hasControl: true, unsupportedWarning };

  const match = bodyText.match(/分类\\s*\\*?\\s*([^\\n]+)/);
  return { selected: match ? match[1].trim().split(/\\s+/)[0] : "", hasControl: false, unsupportedWarning };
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


CATEGORY_SCROLL_BOTTOM_SCRIPT = """
() => {
  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none" && rect.width > 1 && rect.height > 1;
  };
  const dropdowns = [...document.querySelectorAll(".ant-select-dropdown")].filter(visible);
  const dropdown = dropdowns[dropdowns.length - 1];
  if (!dropdown) return { scrolled: false, reason: "visible dropdown not found" };
  const holder = dropdown.querySelector(".rc-virtual-list-holder") || dropdown.querySelector("[class*='virtual-list-holder']") || dropdown;
  const before = holder.scrollTop;
  holder.scrollTop = holder.scrollHeight;
  holder.dispatchEvent(new Event("scroll", { bubbles: true }));
  return {
    scrolled: true,
    before,
    after: holder.scrollTop,
    scrollHeight: holder.scrollHeight,
    clientHeight: holder.clientHeight,
  };
}
"""


CATEGORY_LAST_OPTION_CLICK_SCRIPT = """
({ categoryName }) => {
  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none" && rect.width > 1 && rect.height > 1;
  };
  const dropdowns = [...document.querySelectorAll(".ant-select-dropdown")].filter(visible);
  const dropdown = dropdowns[dropdowns.length - 1];
  if (!dropdown) return { clicked: false, reason: "visible dropdown not found" };
  const options = [...dropdown.querySelectorAll(".ant-select-item-option")].filter(visible);
  const last = options[options.length - 1];
  if (!last) return { clicked: false, reason: "last option not found" };
  const text = (last.getAttribute("title") || last.innerText || last.textContent || "").trim();
  if (text !== categoryName && !text.includes(categoryName)) {
    return { clicked: false, reason: "last option text mismatch", text, optionCount: options.length };
  }
  last.scrollIntoView({ block: "center", inline: "nearest" });
  last.click();
  return { clicked: true, text, optionCount: options.length };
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


SKU_IMAGE_SUPPORT_SCRIPT = """
() => {
  const visible = (el) => {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none" && rect.width > 1 && rect.height > 1;
  };
  const textOf = (el) => [
    el.innerText,
    el.textContent,
    el.getAttribute("aria-label"),
    el.getAttribute("title"),
    el.parentElement?.innerText,
    el.parentElement?.parentElement?.innerText,
  ].filter(Boolean).join(" ");
  const candidates = [...document.querySelectorAll("button, [role='switch'], .ant-switch, label, span, div")]
    .filter(visible)
    .map((el) => {
      const rect = el.getBoundingClientRect();
      const text = textOf(el);
      let score = 0;
      if (text.includes("支持添加图片")) score += 30;
      if (text.includes("添加图片")) score += 12;
      if (el.getAttribute("role") === "switch" || String(el.className).includes("switch")) score += 8;
      if (text.includes("删除") || text.includes("商品图片") || text.includes("宝贝图片")) score -= 20;
      return { el, score, text: text.slice(0, 120), rect };
    })
    .filter((item) => item.score > 0)
    .sort((a, b) => b.score - a.score || a.rect.top - b.rect.top);
  const target = candidates[0];
  if (!target) return { enabled: false, reason: "support switch not found" };
  const switchEl = target.el.closest("[role='switch'], .ant-switch, button") || target.el.querySelector("[role='switch'], .ant-switch, button") || target.el;
  const checked = switchEl.getAttribute("aria-checked") === "true" || String(switchEl.className).includes("checked");
  if (!checked) {
    switchEl.scrollIntoView({ block: "center", inline: "nearest" });
    switchEl.click();
  }
  return { enabled: true, wasChecked: checked, text: target.text };
}
"""


SKU_VALUE_VERIFY_SCRIPT = """
({ values }) => {
  const pageText = document.body?.innerText || "";
  const found = [];
  const missing = [];
  for (const value of values || []) {
    if (pageText.includes(String(value))) found.push(String(value));
    else missing.push(String(value));
  }
  return {
    foundCount: found.length,
    expectedCount: (values || []).length,
    found,
    missing,
  };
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
