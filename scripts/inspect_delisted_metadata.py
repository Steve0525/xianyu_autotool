from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit


BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from playwright.sync_api import sync_playwright  # noqa: E402

from app.account_profiles import account_profile_dir  # noqa: E402
from app.database import get_xianyu_account  # noqa: E402
from app.services.xianyu_collection import MANAGE_URL  # noqa: E402


KEYWORDS = (
    "下架原因", "下架时间", "违规", "处罚", "小二", "审核", "处置",
    "offShelf", "off_shelf", "downShelf", "down_shelf", "violation",
    "punish", "reason", "gmtModified", "modifyTime", "updateTime",
)


def safe_url(value: str) -> str:
    parts = urlsplit(value)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def snippets(text: str) -> list[str]:
    results = []
    lowered = text.lower()
    for keyword in KEYWORDS:
        index = lowered.find(keyword.lower())
        if index < 0:
            continue
        start = max(0, index - 140)
        end = min(len(text), index + len(keyword) + 260)
        snippet = re.sub(r"\s+", " ", text[start:end])
        if snippet not in results:
            results.append(snippet)
    return results[:12]


def main() -> None:
    account = get_xianyu_account(1)
    if not account:
        raise RuntimeError("来源账号不存在")
    network = []
    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            str(account_profile_dir(account)),
            headless=True,
            viewport={"width": 1600, "height": 1000},
            args=["--disable-blink-features=AutomationControlled"],
        )
        page = context.pages[0] if context.pages else context.new_page()

        def capture(response) -> None:
            if len(network) >= 40:
                return
            url = response.url
            if "goofish.com" not in url and "taobao.com" not in url:
                return
            content_type = response.headers.get("content-type", "")
            if "json" not in content_type and "javascript" not in content_type and "text" not in content_type:
                return
            try:
                body = response.text()
            except Exception:
                return
            found = snippets(body)
            if found:
                network.append({"url": safe_url(url), "status": response.status, "snippets": found})

        page.on("response", capture)
        page.goto(MANAGE_URL, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(2000)
        down = page.get_by_text("下架", exact=True)
        if down.count() < 1:
            raise RuntimeError(f"没有找到下架标签，当前地址：{page.url}")
        down.first.click()
        page.wait_for_timeout(3000)
        inspection = page.evaluate(
            """() => {
              const text = (node) => (node?.innerText || node?.textContent || '').trim();
              const rows = Array.from(document.querySelectorAll('tbody tr')).slice(0, 12).map((row) => ({
                row_text: text(row),
                cells: Array.from(row.querySelectorAll('td')).map((cell) => text(cell)),
                buttons: Array.from(row.querySelectorAll('button, a')).map((node) => ({
                  text: text(node),
                  title: node.getAttribute('title') || '',
                  aria_label: node.getAttribute('aria-label') || '',
                })).filter((item) => item.text || item.title || item.aria_label),
                attributes: Array.from(row.attributes).reduce((result, item) => {
                  if (!/cookie|token|session/i.test(item.name)) result[item.name] = item.value;
                  return result;
                }, {}),
              }));
              const pageText = text(document.body);
              const keywords = ['下架原因', '下架时间', '违规', '处罚', '小二', '审核', '处置'];
              const page_matches = keywords.filter((keyword) => pageText.includes(keyword));
              const headers = Array.from(document.querySelectorAll('thead th')).map((cell) => text(cell));
              return {url: location.href, headers, page_matches, rows};
            }"""
        )
        inspection["network_matches"] = network
        output = BASE_DIR / "data" / "delisted_metadata_inspection.json"
        output.write_text(json.dumps(inspection, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({
            "output": str(output),
            "headers": inspection.get("headers"),
            "page_matches": inspection.get("page_matches"),
            "row_count": len(inspection.get("rows") or []),
            "network_match_count": len(network),
        }, ensure_ascii=False, indent=2))
        context.close()


if __name__ == "__main__":
    main()
