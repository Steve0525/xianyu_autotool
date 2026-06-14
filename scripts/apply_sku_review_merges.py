import csv
import json
import sys
import urllib.request
from pathlib import Path


BASE_URL = "https://open.feishu.cn/open-apis"
APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND_TABLE_ID = "tblVxO6jdNT9Q25Z"
REVIEW_CSV = Path("data/feishu_backups/sku_migration_report_20260521_145414_sku_review.csv")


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


def extract_link_record_ids(value):
    ids = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                ids.extend(item.get("record_ids") or [])
    elif isinstance(value, dict):
        ids.extend(value.get("record_ids") or [])
    return ids


def batch_update(token, updates, chunk_size=500):
    for start in range(0, len(updates), chunk_size):
        chunk = updates[start : start + chunk_size]
        request_json(
            "POST",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND_TABLE_ID}/records/batch_update",
            token,
            {"records": chunk},
        )
        print(f"已重指向 {min(start + chunk_size, len(updates))}/{len(updates)}")


def main():
    token_path = Path("data/secrets/feishu_tenant_access_token.txt")
    if not token_path.exists():
        raise RuntimeError("Missing token file.")
    token = token_path.read_text(encoding="utf-8").strip()

    rows = list(csv.DictReader(REVIEW_CSV.open(encoding="utf-8-sig")))
    merge_map = {}
    merge_groups = 0
    for row in rows:
        if (row.get("decision") or "").strip().lower() != "merge":
            continue
        keep = (row.get("keep_record_id") or "").strip()
        merge_ids = []
        for col in ("merge_record_ids",):
            merge_ids.extend([x.strip() for x in (row.get(col) or "").replace(";", ",").split(",") if x.strip()])
        if keep and merge_ids:
            merge_groups += 1
            for mid in merge_ids:
                if mid != keep:
                    merge_map[mid] = keep

    records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND_TABLE_ID}/records?page_size=500", token)
    updates = []
    affected_merge_ids = set()
    for record in records:
        fields = record.get("fields") or {}
        sku_ids = extract_link_record_ids(fields.get("标准SKU"))
        if not sku_ids:
            continue
        new_ids = [merge_map.get(sid, sid) for sid in sku_ids]
        if new_ids != sku_ids:
            affected_merge_ids.update(sku_ids)
            updates.append({"record_id": record["record_id"], "fields": {"标准SKU": new_ids[:1]}})

    print(json.dumps({
        "merge_groups": merge_groups,
        "merge_sku_ids": len(merge_map),
        "inbound_records_to_update": len(updates),
        "affected_merge_ids_sample": sorted(affected_merge_ids)[:20],
    }, ensure_ascii=False, indent=2))
    if updates:
        batch_update(token, updates)
    print("完成：仅重指向入库表标准SKU，未删除任何SKU记录。")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
