import csv
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path


BASE_URL = "https://open.feishu.cn/open-apis"
APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND = "tblVxO6jdNT9Q25Z"
CSV_PATH = Path("data/feishu_backups/missing_inbound_standard_sku_recommendations.csv")
APP_ID = "cli_a9058b3df6389ccb"


def request_json(method, path, token, body=None):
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
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc
    if payload.get("code") != 0:
        raise RuntimeError(f"{method} {path} failed: code={payload.get('code')} msg={payload.get('msg')}")
    return payload.get("data") or {}


def refresh_tenant_token():
    secret_path = Path("data/secrets/feishu_app_secret.txt")
    if not secret_path.exists():
        raise RuntimeError("token 已失效，且缺少 data/secrets/feishu_app_secret.txt，无法自动刷新。")
    raw = secret_path.read_bytes()
    app_secret = None
    for encoding in ("utf-8-sig", "utf-16", "gbk"):
        try:
            app_secret = raw.decode(encoding).strip()
            break
        except UnicodeDecodeError:
            pass
    if not app_secret:
        raise RuntimeError("无法读取 feishu_app_secret.txt，请确认文件中只包含 App Secret。")
    req = urllib.request.Request(
        f"{BASE_URL}/auth/v3/tenant_access_token/internal",
        data=json.dumps({"app_id": APP_ID, "app_secret": app_secret}).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if payload.get("code") != 0:
        raise RuntimeError(f"获取 tenant_access_token 失败：code={payload.get('code')} msg={payload.get('msg')}")
    token = payload["tenant_access_token"]
    token_path = Path("data/secrets/feishu_tenant_access_token.txt")
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(token, encoding="utf-8")
    return token


def all_pages(path, token):
    items = []
    page_token = ""
    while True:
        sep = "&" if "?" in path else "?"
        paged = f"{path}{sep}page_token={page_token}" if page_token else path
        data = request_json("GET", paged, token)
        items.extend(data.get("items") or [])
        if not data.get("has_more"):
            return items
        page_token = data.get("page_token") or ""


def link_ids(value):
    ids = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                ids.extend(item.get("record_ids") or [])
    elif isinstance(value, dict):
        ids.extend(value.get("record_ids") or [])
    return ids


def batch_update(token, updates, chunk_size=100):
    failed = []
    for start in range(0, len(updates), chunk_size):
        chunk = updates[start : start + chunk_size]
        try:
            request_json(
                "POST",
                f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records/batch_update",
                token,
                {"records": chunk},
            )
        except Exception as exc:
            if "99991663" in str(exc) or "Invalid access token" in str(exc):
                raise
            if len(chunk) == 1:
                failed.append({"update": chunk[0], "error": str(exc)})
                continue
            failed.extend(batch_update(token, chunk, max(1, len(chunk) // 2)))
            continue
        print(f"已回写标准SKU {min(start + chunk_size, len(updates))}/{len(updates)}")
    return failed


def main():
    token_path = Path("data/secrets/feishu_tenant_access_token.txt")
    token = token_path.read_text(encoding="utf-8").strip() if token_path.exists() else refresh_tenant_token()
    rows = list(csv.DictReader(CSV_PATH.open(encoding="utf-8-sig")))
    updates = []
    skipped = []
    for row in rows:
        rid = (row.get("record_id") or "").strip()
        sku = (row.get("final_sku_record_id") or "").strip()
        if not rid or not sku:
            skipped.append(rid)
            continue
        updates.append({"record_id": rid, "fields": {"标准SKU": [sku]}})
    print(json.dumps({"to_update": len(updates), "skipped": len(skipped), "skipped_sample": skipped[:20]}, ensure_ascii=False, indent=2))
    try:
        failed = batch_update(token, updates) if updates else []
    except Exception as exc:
        if "99991663" not in str(exc) and "Invalid access token" not in str(exc):
            raise
        print("token 已失效，正在自动刷新 tenant_access_token 后重试...")
        token = refresh_tenant_token()
        failed = batch_update(token, updates) if updates else []
    if failed:
        out = Path("data/feishu_backups/failed_missing_inbound_sku_updates.json")
        out.write_text(json.dumps(failed, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"failed_updates": len(failed), "failed_output": str(out)}, ensure_ascii=False, indent=2))

    records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500", token)
    missing = [r["record_id"] for r in records if not link_ids((r.get("fields") or {}).get("标准SKU"))]
    print(json.dumps({"remaining_missing_standard_sku": len(missing), "remaining_sample": missing[:20]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
