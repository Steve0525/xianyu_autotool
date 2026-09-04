from __future__ import annotations

from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent
PROFILE_ROOT = BASE_DIR / "browser-profiles"


def account_profile_dir(account: dict) -> Path:
    profile_key = str(account.get("profile_key") or "").strip()
    expected = f"account-{int(account['id'])}"
    if profile_key != expected:
        raise ValueError("账号浏览器目录标识无效")
    root = PROFILE_ROOT.resolve()
    path = (PROFILE_ROOT / profile_key).resolve()
    if path.parent != root:
        raise ValueError("账号浏览器目录超出允许范围")
    path.mkdir(parents=True, exist_ok=True)
    return path

