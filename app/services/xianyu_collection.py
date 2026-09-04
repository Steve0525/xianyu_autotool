from __future__ import annotations

import hashlib
import io
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from PIL import Image

from ..account_profiles import account_profile_dir
from ..database import (
    get_collection_batch,
    get_xianyu_account,
    list_collected_items,
    refresh_collection_batch_counts,
    set_trial_items,
    sync_collected_item_to_imported_product,
    update_account_login_status,
    update_collection_batch,
    upsert_collected_item,
)
from ..xianyu_content import is_xianyu_platform_boilerplate


BASE_DIR = Path(__file__).resolve().parent.parent.parent
UPLOAD_DIR = BASE_DIR / "uploads"
MANAGE_URL = "https://seller.goofish.com/?site=COMMONPRO#/seller-item/goods-manage"
EDITOR_URL = "https://seller.goofish.com/?site=COMMONPRO#/seller-item/publish?itemId={item_id}"
PUBLIC_URL = "https://www.goofish.com/item?id={item_id}&categoryId=0"

LEAD_PATTERNS = {
    "phone": re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
    "wechat": re.compile(r"(?:微信|vx|v信|薇信|加微|wechat)", re.I),
    "qq": re.compile(r"(?:QQ|扣扣|企鹅号)\s*[:：]?\s*\d{5,}", re.I),
    "external_platform": re.compile(r"(?:小红书|抖音|微博|淘宝|拼多多|转转|有赞|微店|闲鱼外|站外)", re.I),
    "qr_hint": re.compile(r"(?:二维码|扫码加|扫我|主页联系|私下交易)", re.I),
}


def classify_list_item(item: dict[str, Any]) -> tuple[str, str]:
    title = str(item.get("title") or "")
    if "【专拍】" in title:
        return "excluded_special", "标题包含【专拍】"
    return "eligible", ""


def detect_lead_risks(title: str, description: str) -> list[str]:
    content = f"{title}\n{description}"
    return [name for name, pattern in LEAD_PATTERNS.items() if pattern.search(content)]


def parse_price_range(value: str) -> tuple[float, float]:
    numbers = [float(item) for item in re.findall(r"\d+(?:\.\d+)?", value or "")]
    if not numbers:
        return 0.0, 0.0
    return min(numbers), max(numbers)


def parse_stock(value: str) -> int | None:
    cleaned = (value or "").strip()
    if not cleaned or cleaned == "-":
        return None
    match = re.search(r"-?\d+", cleaned)
    return int(match.group()) if match else None


def should_collect_detail(summary: dict[str, Any], selected_refresh: bool) -> bool:
    if selected_refresh and not summary.get("is_trial"):
        return False
    return summary.get("status") in {"eligible", "failed", "incomplete"}


def collect_batch(batch_id: int) -> None:
    from playwright.sync_api import sync_playwright

    batch = get_collection_batch(batch_id)
    if not batch:
        raise ValueError("采集批次不存在")
    account = get_xianyu_account(int(batch["source_account_id"]))
    if not account:
        raise ValueError("来源账号不存在")

    update_collection_batch(
        batch_id,
        status="running",
        error_message="",
        started_at=datetime.now(timezone.utc).isoformat(),
    )
    profile_dir = account_profile_dir(account)
    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            str(profile_dir),
            headless=False,
            no_viewport=True,
            slow_mo=50,
            args=["--start-maximized", "--disable-blink-features=AutomationControlled"],
        )
        page = context.pages[0] if context.pages else context.new_page()
        try:
            if not ensure_logged_in(page, account["id"]):
                update_collection_batch(batch_id, status="needs_login", error_message="请完成闲鱼扫码登录后恢复批次")
                return
            existing_summaries = list_collected_items(batch_id)
            checkpoint = int(batch.get("current_page") or 0)
            known_total = int(batch.get("total_pages") or 0)
            if known_total and checkpoint >= known_total:
                summaries, total_pages = [], known_total
            else:
                summaries, total_pages = scan_delisted_pages(page, batch_id, account["id"])
            merged = {str(item["source_item_id"]): item for item in existing_summaries}
            merged.update({str(item["source_item_id"]): item for item in summaries})
            summaries = list(merged.values())
            update_collection_batch(batch_id, total_pages=total_pages)
            detail_limit = int(batch.get("detail_limit") or 0)
            selected_refresh = any(
                item.get("is_trial")
                and item.get("status") == "incomplete"
                and item.get("exclusion_reason") == "等待详情重新采集"
                for item in summaries
            )
            details_attempted = 0
            for index, summary in enumerate(summaries, start=1):
                if not should_collect_detail(summary, selected_refresh):
                    continue
                raw_snapshot = summary.get("raw_snapshot") or {}
                if summary["status"] == "eligible" and isinstance(raw_snapshot, dict) and raw_snapshot.get("editor"):
                    continue
                if detail_limit and details_attempted >= detail_limit:
                    break
                try:
                    detail = extract_item_detail(page, context, batch_id, summary)
                    collected_item_id = upsert_collected_item(batch_id, account["id"], detail)
                    if summary.get("imported_product_id"):
                        sync_collected_item_to_imported_product(collected_item_id)
                except Exception as exc:
                    failed = dict(summary)
                    failed.update(status="failed", detail_error=str(exc) or repr(exc))
                    upsert_collected_item(batch_id, account["id"], failed)
                details_attempted += 1
                if index % 5 == 0:
                    refresh_collection_batch_counts(batch_id)
            refresh_collection_batch_counts(batch_id)
            # Preserve an explicit user selection during re-collection. Only
            # create representative defaults for a batch that has never been
            # manually selected.
            if not any(item.get("is_trial") for item in list_collected_items(batch_id)):
                set_trial_items(batch_id, limit=8)
            update_collection_batch(
                batch_id,
                status="completed",
                completed_at=datetime.now(timezone.utc).isoformat(),
            )
        finally:
            context.close()


def ensure_logged_in(page: Any, account_id: int) -> bool:
    page.goto(MANAGE_URL, wait_until="domcontentloaded", timeout=45000)
    try:
        page.wait_for_timeout(1500)
    except Exception:
        pass
    for _ in range(180):
        seller_workspace = (
            "seller.goofish.com" in page.url
            and "#/seller-item/" in page.url
        )
        workspace_ready = (
            page.get_by_text("商品管理", exact=True).count()
            or page.get_by_text("下架", exact=True).count()
            or page.get_by_text("在卖", exact=True).count()
        )
        login_page = "#/login" in page.url or "login.taobao.com" in page.url
        if not login_page and (seller_workspace or workspace_ready):
            update_account_login_status(account_id, "ready")
            return True
        update_account_login_status(account_id, "needs_login")
        try:
            page.wait_for_timeout(1000)
        except Exception:
            break
    return False


def scan_delisted_pages(page: Any, batch_id: int, account_id: int) -> tuple[list[dict[str, Any]], int]:
    down = page.get_by_text("下架", exact=True)
    for _ in range(30):
        if down.count() >= 1:
            break
        page.wait_for_timeout(500)
    if down.count() < 1:
        raise RuntimeError("没有找到下架商品筛选")
    down.first.click()
    page.wait_for_timeout(1000)
    total_pages = page.evaluate(
        r"""() => {
          const text = document.body.innerText || '';
          const match = text.match(/\/(\d+)\s*到第/);
          return match ? Number(match[1]) : 1;
        }"""
    )
    batch = get_collection_batch(batch_id) or {}
    checkpoint = int(batch.get("current_page") or 0)
    known_total = int(batch.get("total_pages") or 0)
    start_page = checkpoint + 1 if checkpoint and known_total else 1
    if start_page > int(total_pages):
        return [], int(total_pages)
    next_button = None
    for _ in range(1, start_page):
        next_button = page.locator("li.ant-pagination-next button")
        if next_button.count() != 1:
            next_button = page.locator("button[aria-label='right']")
        if next_button.count() != 1 or not next_button.is_enabled():
            raise RuntimeError("无法恢复到上次采集页码")
        next_button.click()
        page.wait_for_timeout(350)
    summaries: list[dict[str, Any]] = []
    for page_number in range(start_page, max(1, int(total_pages)) + 1):
        rows = page.evaluate(LIST_ROWS_SCRIPT)
        if not rows and page_number == 1:
            raise RuntimeError("下架商品列表为空或页面结构已变化")
        for row in rows:
            row["stock"] = parse_stock(row.get("stock_text", ""))
            row["price_min"], row["price_max"] = parse_price_range(row.get("price_text", ""))
            row["source_url"] = row.get("source_url") or PUBLIC_URL.format(item_id=row["source_item_id"])
            row["status"], row["exclusion_reason"] = classify_list_item(row)
            stored_row = dict(row)
            if row["status"] == "eligible":
                stored_row.update(
                    status="incomplete",
                    exclusion_reason="等待详情采集",
                    missing_fields=["detail"],
                )
            upsert_collected_item(batch_id, account_id, stored_row)
            summaries.append(row)
        refresh_collection_batch_counts(batch_id)
        update_collection_batch(batch_id, current_page=page_number, total_pages=total_pages)
        if page_number >= total_pages:
            break
        next_button = page.locator("li.ant-pagination-next button")
        if next_button.count() != 1:
            next_button = page.locator("button[aria-label='right']")
        if next_button.count() != 1 or not next_button.is_enabled():
            raise RuntimeError(f"无法从第 {page_number} 页进入下一页")
        next_button.click()
        page.wait_for_timeout(700)
    return summaries, int(total_pages)


def extract_item_detail(page: Any, context: Any, batch_id: int, summary: dict[str, Any]) -> dict[str, Any]:
    item_id = summary["source_item_id"]
    page.goto(EDITOR_URL.format(item_id=item_id), wait_until="domcontentloaded", timeout=45000)
    if "#/login" in page.url:
        raise RuntimeError("采集过程中登录已失效")
    editor: dict[str, Any] = {}
    editor_originals: list[str] = []
    for _ in range(10):
        editor = page.evaluate(EDITOR_DETAIL_SCRIPT)
        editor_originals = [
            str(url) for url in (editor.get("image_urls") or [])
            if "xy_item" in str(url)
        ]
        if editor_originals and editor.get("description"):
            break
        page.wait_for_timeout(500)

    # The seller editor is authoritative and normally contains every original
    # image. Only visit the public page as a fallback; repeated public-page
    # navigation can be throttled into a generic Xianyu landing page.
    public: dict[str, Any] = {}
    if not editor_originals or not editor.get("description"):
        page.goto(PUBLIC_URL.format(item_id=item_id), wait_until="domcontentloaded", timeout=45000)
        for _ in range(8):
            public = page.evaluate(PUBLIC_DETAIL_SCRIPT)
            if public.get("image_urls") or public.get("description"):
                break
            page.wait_for_timeout(500)

    # The public page title may be truncated by the browser/SEO layer. The seller
    # editor contains the authoritative value that will be filled during publish.
    title = clean_title(editor.get("title") or public.get("title") or summary.get("title") or "")
    description = clean_description(editor.get("description") or public.get("description") or "")
    editor_image_urls = [normalize_image_url(url) for url in editor_originals]
    public_image_urls = [normalize_image_url(str(url)) for url in (public.get("image_urls") or [])]
    image_urls = editor_image_urls or public_image_urls
    spec_groups = editor.get("spec_groups") or []
    sku_items = editor.get("sku_items") or []
    spec_image_urls = [
        str(value.get("image_url") or "")
        for group in spec_groups
        for value in group.get("values") or []
        if isinstance(value, dict) and value.get("image_url")
    ]
    asset_paths, asset_map = download_image_assets(
        context,
        batch_id,
        item_id,
        [*image_urls, *spec_image_urls],
    )
    image_paths = [asset_map[url] for url in image_urls if url in asset_map]
    for group in spec_groups:
        for value in group.get("values") or []:
            if isinstance(value, dict):
                value["image_path"] = asset_map.get(str(value.get("image_url") or ""), "")
    if spec_groups:
        first_group = spec_groups[0]
        first_group_name = str(first_group.get("name") or "")
        value_images = {
            str(value.get("name") or ""): str(value.get("image_path") or "")
            for value in first_group.get("values") or []
            if isinstance(value, dict)
        }
        for sku in sku_items:
            spec_values = sku.get("spec_values") or {}
            if isinstance(spec_values, dict):
                sku["image_path"] = value_images.get(str(spec_values.get(first_group_name) or ""), "")
    publish_settings = editor.get("publish_settings") or {}
    if not sku_items:
        sku_items = [{
            "name": "单规格",
            "spec_values": {},
            "price": summary.get("price_min") or editor.get("price") or 0,
            "stock": summary.get("stock") or editor.get("stock") or 0,
            "image_path": image_paths[0] if image_paths else "",
        }]
    risks = detect_lead_risks(title, description)
    missing = []
    if not title:
        missing.append("title")
    if not description:
        missing.append("description")
    if not image_paths:
        missing.append("images")
    if not any(float(sku.get("price") or 0) > 0 for sku in sku_items):
        missing.append("price")
    # Zero/unknown source stock is allowed for manual recovery. The operator
    # can edit target stock before publishing. Risk matches remain visible as
    # warnings but no longer quarantine the row; only 【专拍】 is isolated.
    status = "incomplete" if missing else "eligible"
    result = dict(summary)
    result.update(
        title=title,
        description=description,
        image_paths=image_paths,
        spec_groups=spec_groups,
        sku_items=sku_items,
        publish_settings=publish_settings,
        risk_flags=risks,
        missing_fields=missing,
        status=status,
        raw_snapshot={"list": summary, "editor": editor, "public": public},
    )
    return result


def download_image_assets(
    context: Any,
    batch_id: int,
    item_id: str,
    urls: list[str],
) -> tuple[list[str], dict[str, str]]:
    target_dir = UPLOAD_DIR / "recovered" / f"batch-{batch_id}" / str(item_id)
    target_dir.mkdir(parents=True, exist_ok=True)
    paths: list[str] = []
    path_by_url: dict[str, str] = {}
    seen: set[str] = set()
    for position, url in enumerate(urls[:20]):
        if not url or url in seen:
            continue
        seen.add(url)
        try:
            response = context.request.get(url, timeout=20000)
            if not response.ok:
                continue
            body = response.body()
            if is_low_resolution_image(body):
                # Never persist the 170px seller-editor thumbnail as a listing
                # asset. The item stays incomplete if the original URL cannot
                # provide a sufficiently large image.
                continue
            digest = hashlib.sha256(body).hexdigest()[:16]
            content_type = response.headers.get("content-type", "").split(";", 1)[0]
            suffix = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}.get(content_type)
            if not suffix:
                suffix = Path(urlparse(url).path).suffix.lower()
                if suffix not in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic"}:
                    suffix = ".jpg"
            target = target_dir / f"{position + 1:02d}_{digest}{suffix}"
            if not target.exists():
                target.write_bytes(body)
            relative_path = "/" + target.relative_to(BASE_DIR).as_posix()
            paths.append(relative_path)
            path_by_url[url] = relative_path
        except Exception:
            continue
    return paths, path_by_url


def is_low_resolution_image(body: bytes) -> bool:
    try:
        with Image.open(io.BytesIO(body)) as opened:
            width, height = opened.size
        return max(width, height) < 500 and len(body) < 100_000
    except Exception:
        return True


def clean_title(value: str) -> str:
    title = re.sub(r"\s+", " ", str(value or "")).strip()
    return re.sub(r"[_-]?闲鱼$", "", title).strip()


def clean_description(value: str) -> str:
    description = re.sub(r"\n{3,}", "\n\n", str(value or "").replace("\r\n", "\n")).strip()
    # A throttled/public fallback can return Xianyu's landing-page SEO copy.
    # Treat it as missing instead of silently turning it into product content.
    return "" if is_xianyu_platform_boilerplate(description) else description


def normalize_image_url(value: str) -> str:
    """Remove Alibaba thumbnail transforms while preserving the original asset."""
    return re.sub(r"_(?:\d+x\d+|Q\d+).*$", "", value.split("?", 1)[0])


LIST_ROWS_SCRIPT = r"""
() => Array.from(document.querySelectorAll('tbody tr')).map((row) => {
  const cells = Array.from(row.querySelectorAll('td'));
  const text = (node) => (node?.innerText || node?.textContent || '').trim();
  const itemCell = cells[1];
  const link = itemCell?.querySelector('a[href*="/item?id="]');
  const sourceUrl = link?.href || '';
  const idMatch = (text(itemCell) + ' ' + sourceUrl).match(/(?:商品ID\s*)?(\d{10,})/);
  const titleLink = Array.from(itemCell?.querySelectorAll('a') || []).find((a) => text(a));
  if (!idMatch || !titleLink) return null;
  return {
    source_item_id: idMatch[1],
    source_url: sourceUrl,
    title: text(titleLink),
    price_text: text(cells[2]),
    stock_text: text(cells[3]),
    created_time: text(cells[5]),
  };
}).filter(Boolean)
"""


EDITOR_DETAIL_SCRIPT = r"""
() => {
  const text = (node) => (node?.innerText || node?.textContent || '').trim();
  const bodyText = text(document.body);
  const editableTexts = Array.from(document.querySelectorAll('[contenteditable="true"], textarea'))
    .map((node) => (node.value || text(node)).trim()).filter(Boolean);
  let description = editableTexts.sort((a, b) => b.length - a.length)[0] || '';
  if (!description) {
    const match = bodyText.match(/宝贝描述\s*\*?\s*([\s\S]{1,1500}?)\s*\d+\/1500/);
    description = match ? match[1].trim() : '';
  }
  const lines = description.split(/\n+/).map((line) => line.trim()).filter(Boolean);
  const specInputs = Array.from(document.querySelectorAll('input[placeholder*="请输入具体的"]'));
  const groups = new Map();
  for (const input of specInputs) {
    const placeholder = input.getAttribute('placeholder') || '';
    const name = placeholder.replace('请输入具体的', '').trim() || '商品类型';
    if (!groups.has(name)) groups.set(name, []);
    if (!input.value) continue;
    let ancestor = input.parentElement;
    let imageUrl = '';
    for (let depth = 0; ancestor && depth < 6; depth += 1, ancestor = ancestor.parentElement) {
      const image = ancestor.querySelector('img');
      const candidate = image?.currentSrc || image?.src || '';
      if (/xy_item|mtopupload/.test(candidate)) { imageUrl = candidate; break; }
    }
    const valueName = input.value.trim();
    if (!groups.get(name).some((value) => value.name === valueName)) {
      groups.get(name).push({name: valueName, image_url: imageUrl});
    }
  }
  const specGroups = Array.from(groups.entries()).map(([name, values]) => ({name, values}));
  const groupNames = specGroups.map((group) => group.name);
  const skuItems = [];
  for (const row of Array.from(document.querySelectorAll('table tbody tr'))) {
    const cells = Array.from(row.querySelectorAll('td'));
    const priceInput = row.querySelector('input[placeholder="0.00"]');
    const stockInput = row.querySelector('input[placeholder="0"]');
    if (!priceInput || !stockInput) continue;
    const values = cells.slice(0, groupNames.length).map((cell) => text(cell));
    const specValues = {};
    groupNames.forEach((name, index) => { if (values[index]) specValues[name] = values[index]; });
    skuItems.push({
      name: values.join(' / ') || '单规格',
      spec_values: specValues,
      price: Number(priceInput.value || 0),
      stock: Number(stockInput.value || 0),
      image_path: '',
    });
  }
  const singlePrice = document.querySelector('input[placeholder="0.00"]');
  const stockInputs = Array.from(document.querySelectorAll('input')).filter((input) => /^\d+$/.test(input.value || ''));
  const checkedRadio = document.querySelector('input[type="radio"]:checked');
  const checkedServices = Array.from(document.querySelectorAll('[role="switch"][aria-checked="true"], input[type="checkbox"]:checked'))
    .map((node) => text(node.closest('label') || node.parentElement?.parentElement)).filter(Boolean);
  const locationMatch = bodyText.match(/宝贝所在地\s*([^\n]+)/);
  const categoryMatch = bodyText.match(/分类\s*\*?\s*([^\n]+)/);
  const imageUrls = [];
  const addImage = (value) => {
    const src = String(value || '').replace(/&amp;/g, '&');
    if (!/xy_item/.test(src) || imageUrls.includes(src)) return;
    imageUrls.push(src);
  };
  for (const img of Array.from(document.images)) addImage(img.currentSrc || img.src);
  for (const node of Array.from(document.querySelectorAll('[data-src], [data-lazy-src], [style*="xy_item"]'))) {
    addImage(node.getAttribute('data-src'));
    addImage(node.getAttribute('data-lazy-src'));
    const match = (node.getAttribute('style') || '').match(/https?:\/\/[^)'"\s]+xy_item[^)'"\s]*/g) || [];
    match.forEach(addImage);
  }
  return {
    title: lines[0] || '',
    description,
    spec_groups: specGroups,
    sku_items: skuItems,
    price: Number(singlePrice?.value || 0),
    stock: Number(stockInputs.at(-1)?.value || 0),
    publish_settings: {
      category: categoryMatch ? categoryMatch[1].trim() : '',
      shipping_mode: text(checkedRadio?.closest('label') || checkedRadio?.parentElement) || '',
      service_options: checkedServices,
      location: locationMatch ? locationMatch[1].trim() : '',
      raw_labels: bodyText.slice(0, 8000),
    },
    image_urls: imageUrls,
  };
}
"""


PUBLIC_DETAIL_SCRIPT = r"""
() => {
  const meta = (selector) => document.querySelector(selector)?.content || '';
  const normalize = (src) => {
    try {
      const url = new URL(src, location.href);
      url.search = '';
      return url.href.replace(/_(?:\d+x\d+|Q\d+).*$/, '');
    } catch { return src; }
  };
  const sellerLink = Array.from(document.querySelectorAll('a[href*="/personal?userId="]'))[0];
  let sellerId = '';
  try {
    sellerId = sellerLink ? new URL(sellerLink.href, location.href).searchParams.get('userId') || '' : '';
  } catch {}
  const images = [];
  for (const img of Array.from(document.images)) {
    const src = img.currentSrc || img.src || '';
    // Recommendation cards use mtopupload too. Original listing images use
    // xy_item and are scoped under the current seller's user id.
    if (!/xy_item/.test(src)) continue;
    if (sellerId && !src.includes(`/${sellerId}/`)) continue;
    const clean = normalize(src);
    if (!images.includes(clean)) images.push(clean);
  }
  const title = meta('meta[property="og:title"]') || document.title || '';
  return {
    title,
    description: meta('meta[property="og:description"]') || meta('meta[name="description"]') || '',
    image_urls: images,
  };
}
"""
