import json
import urllib.error
import urllib.request
from pathlib import Path


BASE_URL = "https://open.feishu.cn/open-apis"
APP_ID = "cli_a9058b3df6389ccb"
TOKEN_PATH = Path("data/secrets/feishu_tenant_access_token.txt")
SECRET_PATH = Path("data/secrets/feishu_app_secret.txt")


def read_secret():
    raw = SECRET_PATH.read_bytes()
    for encoding in ("utf-8-sig", "utf-16", "gbk"):
        try:
            value = raw.decode(encoding).strip()
            if value:
                return value
        except UnicodeDecodeError:
            pass
    raise RuntimeError("无法读取 feishu_app_secret.txt")


def refresh_tenant_token():
    if not SECRET_PATH.exists():
        raise RuntimeError("缺少 data/secrets/feishu_app_secret.txt，无法刷新 token。")
    body = json.dumps({"app_id": APP_ID, "app_secret": read_secret()}).encode("utf-8")
    req = urllib.request.Request(
        f"{BASE_URL}/auth/v3/tenant_access_token/internal",
        data=body,
        method="POST",
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if payload.get("code") != 0:
        raise RuntimeError(f"获取 tenant_access_token 失败：code={payload.get('code')} msg={payload.get('msg')}")
    token = payload["tenant_access_token"]
    TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_PATH.write_text(token, encoding="utf-8")
    return token


def get_token():
    if TOKEN_PATH.exists():
        return TOKEN_PATH.read_text(encoding="utf-8").strip()
    return refresh_tenant_token()


def request_json(method, path, token=None, body=None, retry=True):
    token = token or get_token()
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        f"{BASE_URL}{path}",
        data=data,
        method=method,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        if retry and ("99991663" in detail or "Invalid access token" in detail):
            return request_json(method, path, refresh_tenant_token(), body, retry=False)
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc
    if payload.get("code") != 0:
        msg = json.dumps(payload, ensure_ascii=False)
        if retry and ("99991663" in msg or "Invalid access token" in msg):
            return request_json(method, path, refresh_tenant_token(), body, retry=False)
        raise RuntimeError(f"{method} {path} failed: code={payload.get('code')} msg={payload.get('msg')}")
    return payload.get("data") or {}


def all_pages(path):
    items = []
    page_token = ""
    while True:
        sep = "&" if "?" in path else "?"
        paged = f"{path}{sep}page_token={page_token}" if page_token else path
        data = request_json("GET", paged)
        items.extend(data.get("items") or [])
        if not data.get("has_more"):
            return items
        page_token = data.get("page_token") or ""
