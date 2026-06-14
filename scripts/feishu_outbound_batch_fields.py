import json
import sys
import urllib.request
from pathlib import Path


BASE_URL = "https://open.feishu.cn/open-apis"
APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND_TABLE_ID = "tblVxO6jdNT9Q25Z"


def request_json(method, path, token, body=None):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        f"{BASE_URL}{path}",
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if payload.get("code") != 0:
        raise RuntimeError(f"{method} {path} failed: code={payload.get('code')} msg={payload.get('msg')}")
    return payload.get("data") or {}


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


def main():
    token_path = Path("data/secrets/feishu_tenant_access_token.txt")
    if not token_path.exists():
        raise RuntimeError("Missing data/secrets/feishu_tenant_access_token.txt")
    token = token_path.read_text(encoding="utf-8").strip()

    tables = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables?page_size=100", token)
    outbound = next((t for t in tables if t.get("name") == "库存出库管理_1"), None)
    if not outbound:
        raise RuntimeError("找不到库存出库管理_1")

    table_id = outbound["table_id"]
    fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields?page_size=100", token)
    names = {f.get("field_name") for f in fields}
    created = []
    if "出库批次" not in names:
        request_json(
            "POST",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields",
            token,
            body={
                "field_name": "出库批次",
                "type": 18,
                "property": {"multiple": False, "table_id": INBOUND_TABLE_ID},
            },
        )
        created.append("出库批次")

    records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/records?page_size=500", token)
    missing = []
    for record in records:
        fields = record.get("fields") or {}
        value = fields.get("出库批次")
        has_record_ids = False
        if isinstance(value, list):
            has_record_ids = any(item.get("record_ids") for item in value if isinstance(item, dict))
        elif isinstance(value, dict):
            has_record_ids = bool(value.get("record_ids"))
        if not has_record_ids:
            missing.append(record["record_id"])

    print(json.dumps({"created_fields": created, "outbound_records": len(records), "missing_batch": len(missing), "missing_batch_sample": missing[:50]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
