import csv
import datetime as dt
import json
import sys
import urllib.request
from pathlib import Path


BASE_URL = "https://open.feishu.cn/open-apis"
APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
SKU_TABLE_ID = "tblEuHjWUyEMAlmP"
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


def ensure_field(token, fields, field_name, field_type, property_=None):
    existing = next((f for f in fields if f.get("field_name") == field_name), None)
    if existing:
        return existing
    body = {"field_name": field_name, "type": field_type}
    if property_:
        body["property"] = property_
    data = request_json(
        "POST",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE_ID}/fields",
        token,
        body,
    )
    field = data.get("field") or data
    fields.append(field)
    print(f"已新增字段：{field_name}")
    return field


def batch_update(token, updates, chunk_size=500):
    for start in range(0, len(updates), chunk_size):
        chunk = updates[start : start + chunk_size]
        request_json(
            "POST",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE_ID}/records/batch_update",
            token,
            {"records": chunk},
        )
        print(f"已标记SKU {min(start + chunk_size, len(updates))}/{len(updates)}")


def main():
    token_path = Path("data/secrets/feishu_tenant_access_token.txt")
    if not token_path.exists():
        raise RuntimeError("Missing data/secrets/feishu_tenant_access_token.txt")
    token = token_path.read_text(encoding="utf-8").strip()

    fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE_ID}/fields?page_size=100", token)
    ensure_field(
        token,
        fields,
        "SKU状态",
        3,
        {"options": [{"name": "启用"}, {"name": "已合并停用"}, {"name": "待确认"}]},
    )
    ensure_field(
        token,
        fields,
        "合并至SKU",
        18,
        {"multiple": False, "table_id": SKU_TABLE_ID},
    )
    ensure_field(token, fields, "合并备注", 1)

    rows = list(csv.DictReader(REVIEW_CSV.open(encoding="utf-8-sig")))
    updates_by_sku = {}
    merge_groups = 0
    for row in rows:
        if (row.get("decision") or "").strip().lower() != "merge":
            continue
        keep_id = (row.get("keep_record_id") or "").strip()
        merge_ids = [x.strip() for x in (row.get("merge_record_ids") or "").replace(";", ",").split(",") if x.strip()]
        if not keep_id or not merge_ids:
            continue
        merge_groups += 1
        reason = (row.get("reason") or "").strip()
        note = f"按SKU审核表第{row.get('group_id')}组合并至 {keep_id}"
        if reason:
            note += f"；原因：{reason}"
        note += f"；执行时间：{dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
        for sku_id in merge_ids:
            if sku_id == keep_id:
                continue
            updates_by_sku[sku_id] = {
                "record_id": sku_id,
                "fields": {
                    "SKU状态": "已合并停用",
                    "合并至SKU": [keep_id],
                    "合并备注": note,
                },
            }

    updates = list(updates_by_sku.values())
    print(json.dumps({"merge_groups": merge_groups, "sku_records_to_mark": len(updates)}, ensure_ascii=False, indent=2))
    if updates:
        batch_update(token, updates)
    print("完成：已逻辑停用被合并SKU，未删除任何SKU记录。")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
