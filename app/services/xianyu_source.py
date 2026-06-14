from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


BASE_DIR = Path(__file__).resolve().parent.parent.parent
SOURCE_PROFILE_DIR = BASE_DIR / "browser-profile"


class XianyuSourceError(RuntimeError):
    pass


def import_xianyu_source(url: str, upload_dir: Path) -> dict[str, Any]:
    source_url = normalize_source_url(url)
    upload_dir.mkdir(parents=True, exist_ok=True)
    SOURCE_PROFILE_DIR.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            str(SOURCE_PROFILE_DIR),
            headless=False,
            no_viewport=True,
            args=["--start-maximized"],
        )
        page = context.pages[0] if context.pages else context.new_page()
        try:
            page.goto(source_url, wait_until="domcontentloaded", timeout=45000)
            wait_for_readable_page(page)
            data = extract_page_data(page, source_url)
            image_paths = download_images(page, data.get("images", []), upload_dir)
        finally:
            context.close()

    title = clean_text(data.get("title") or "")
    description = clean_text(data.get("description") or "")
    price = data.get("price")
    return {
        "source_url": source_url,
        "title": title or "闲鱼来源商品",
        "description": description,
        "price": float(price or 0),
        "stock": 1,
        "image_paths": image_paths,
    }


def normalize_source_url(url: str) -> str:
    cleaned = (url or "").strip()
    if not cleaned:
        raise XianyuSourceError("请先粘贴闲鱼商品链接")
    if not re.match(r"^https?://", cleaned, re.I):
        cleaned = "https://" + cleaned
    parsed = urlparse(cleaned)
    if not parsed.netloc:
        raise XianyuSourceError("链接格式不正确")
    return cleaned


def wait_for_readable_page(page: Any) -> None:
    try:
        page.wait_for_load_state("networkidle", timeout=10000)
    except PlaywrightTimeoutError:
        pass
    try:
        page.wait_for_timeout(2500)
    except PlaywrightTimeoutError:
        pass


def extract_page_data(page: Any, source_url: str) -> dict[str, Any]:
    return page.evaluate(
        """
        (sourceUrl) => {
          const clean = (value) => (value || '').replace(/\\s+/g, ' ').trim();
          const meta = (selector) => clean(document.querySelector(selector)?.content);
          const visibleText = (element) => {
            if (!element) return '';
            const style = window.getComputedStyle(element);
            if (style.visibility === 'hidden' || style.display === 'none') return '';
            return clean(element.innerText || element.textContent || '');
          };
          const titleCandidates = [
            meta('meta[property="og:title"]'),
            meta('meta[name="twitter:title"]'),
            clean(document.querySelector('h1')?.innerText),
            clean(document.title).replace(/[-_]?闲鱼.*/, ''),
          ].filter(Boolean);

          const bodyTexts = Array.from(document.querySelectorAll('h1,h2,[class*="title"],[class*="desc"],[class*="content"],p,span,div'))
            .map(visibleText)
            .filter((text) => text.length >= 8 && text.length <= 1500)
            .filter((text) => !/(登录|扫码|验证码|通知|消息|下载|发布|客服)/.test(text));

          const descriptionCandidates = [
            meta('meta[name="description"]'),
            meta('meta[property="og:description"]'),
            ...bodyTexts.filter((text) => text.length >= 20),
          ].filter(Boolean);

          const body = clean(document.body?.innerText || '');
          const priceMatch = body.match(/[¥￥]\\s*([0-9]+(?:\\.[0-9]{1,2})?)/) || body.match(/(?:价格|售价)\\D{0,8}([0-9]+(?:\\.[0-9]{1,2})?)/);
          const images = [];
          const pushImage = (src) => {
            if (!src || src.startsWith('data:') || src.startsWith('blob:')) return;
            const absolute = new URL(src, sourceUrl).href;
            if (images.includes(absolute)) return;
            if (/avatar|logo|icon|sprite|qrcode|qr_code/i.test(absolute)) return;
            images.push(absolute);
          };
          pushImage(meta('meta[property="og:image"]'));
          for (const img of Array.from(document.images)) {
            const rect = img.getBoundingClientRect();
            const src = img.currentSrc || img.src || img.getAttribute('data-src') || img.getAttribute('data-lazy');
            if (rect.width >= 80 && rect.height >= 80) pushImage(src);
          }

          return {
            title: titleCandidates[0] || '',
            description: descriptionCandidates[0] || '',
            price: priceMatch ? Number(priceMatch[1]) : 0,
            images: images.slice(0, 12),
          };
        }
        """,
        source_url,
    )


def download_images(page: Any, image_urls: list[str], upload_dir: Path) -> list[str]:
    paths: list[str] = []
    for image_url in image_urls:
        if len(paths) >= 9:
            break
        try:
            absolute_url = urljoin(page.url, image_url)
            response = page.context.request.get(absolute_url, timeout=15000)
            if not response.ok:
                continue
            content_type = response.headers.get("content-type", "")
            if content_type and not content_type.startswith("image/"):
                continue
            suffix = suffix_from_content_type(content_type) or suffix_from_url(absolute_url)
            filename = f"xianyu_source_{uuid.uuid4().hex}{suffix}"
            target = upload_dir / filename
            target.write_bytes(response.body())
            paths.append(f"/uploads/{filename}")
        except Exception:
            continue
    return paths


def suffix_from_content_type(content_type: str) -> str:
    content_type = content_type.split(";", 1)[0].strip().lower()
    return {
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/gif": ".gif",
    }.get(content_type, "")


def suffix_from_url(url: str) -> str:
    suffix = Path(urlparse(url).path).suffix.lower()
    if suffix in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
        return suffix
    return ".jpg"


def clean_text(value: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", value.replace("\r\n", "\n")).strip()
