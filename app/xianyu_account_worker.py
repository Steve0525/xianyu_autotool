from __future__ import annotations

import sys

from playwright.sync_api import sync_playwright

from .account_profiles import account_profile_dir
from .database import get_xianyu_account, init_db, update_account_login_status
from .services.xianyu_collection import MANAGE_URL


def main() -> int:
    if len(sys.argv) != 2:
        return 2
    account_id = int(sys.argv[1])
    init_db()
    account = get_xianyu_account(account_id)
    if not account:
        return 1
    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            str(account_profile_dir(account)),
            headless=False,
            no_viewport=True,
            args=["--start-maximized", "--disable-blink-features=AutomationControlled"],
        )
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(MANAGE_URL, wait_until="domcontentloaded", timeout=45000)
        update_account_login_status(account_id, "needs_login")
        for _ in range(600):
            if "#/login" not in page.url and page.get_by_text("商品管理", exact=True).count():
                update_account_login_status(account_id, "ready")
                page.wait_for_timeout(1500)
                break
            page.wait_for_timeout(1000)
            if context.pages == []:
                break
        context.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
