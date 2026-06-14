import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path


BASE_URL = "https://open.feishu.cn/open-apis"
APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND_TABLE_ID = "tblVxO6jdNT9Q25Z"


def request_json(method, path, token=None, body=None):
    data = None
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(f"{BASE_URL}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc
    if payload.get("code") != 0:
        raise RuntimeError(f"Feishu API failed: {method} {path} code={payload.get('code')} msg={payload.get('msg')}")
    return payload.get("data") or {}


def get_token(app_id, app_secret):
    payload = {
        "app_id": app_id,
        "app_secret": app_secret,
    }
    req = urllib.request.Request(
        f"{BASE_URL}/auth/v3/tenant_access_token/internal",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if data.get("code") != 0:
        raise RuntimeError(f"获取 tenant_access_token 失败：code={data.get('code')} msg={data.get('msg')}")
    return data["tenant_access_token"]


def all_pages(path, token):
    items = []
    page_token = ""
    while True:
        sep = "&" if "?" in path else "?"
        paged = f"{path}{sep}page_token={urllib.parse.quote(page_token)}" if page_token else path
        data = request_json("GET", paged, token=token)
        items.extend(data.get("items") or [])
        if not data.get("has_more"):
            return items
        page_token = data.get("page_token") or ""


def normalize_text(value):
    if value is None:
        return ""
    if isinstance(value, list):
        return " ".join(normalize_text(v) for v in value).strip()
    if isinstance(value, dict):
        for key in ("text", "name", "value"):
            if key in value:
                return normalize_text(value[key])
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value).strip()


def normalize_number(value):
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = normalize_text(value)
    text = re.sub(r"[￥¥,\s]", "", text)
    try:
        return float(text)
    except ValueError:
        return None


def normalize_date(value):
    if value is None or value == "":
        return ""
    if isinstance(value, list) and value:
        return normalize_date(value[0])
    raw = normalize_text(value)
    if raw.isdigit() and len(raw) == 13:
        return dt.datetime.fromtimestamp(int(raw) / 1000).strftime("%Y-%m-%d")
    if raw.isdigit() and len(raw) == 10:
        return dt.datetime.fromtimestamp(int(raw)).strftime("%Y-%m-%d")
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y年%m月%d日"):
        try:
            return dt.datetime.strptime(raw[: len(fmt)], fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return raw


def option_maps(fields):
    maps = {}
    for field in fields:
        name = field.get("field_name")
        options = (field.get("property") or {}).get("options") or []
        mapping = {}
        for option in options:
            oid = option.get("id")
            oname = option.get("name")
            if oid and oname:
                mapping[oid] = oname
                mapping[oid.lower()] = oname
        if name and mapping:
            maps[name] = mapping
    return maps


def add_lookup_option_maps(maps, fields, token, app_token):
    for field in fields:
        name = field.get("field_name")
        prop = field.get("property") or {}
        target_table = prop.get("target_table") or (prop.get("filter_info") or {}).get("target_table")
        target_field = prop.get("target_field")
        if not name or not target_table or not target_field:
            continue
        target_fields = all_pages(f"/bitable/v1/apps/{app_token}/tables/{target_table}/fields?page_size=100", token)
        source = next((f for f in target_fields if f.get("field_id") == target_field or f.get("field_name") == target_field), None)
        if not source:
            continue
        source_maps = option_maps([source])
        if source_maps:
            maps[name] = next(iter(source_maps.values()))


def field_text(record, field_name, maps):
    raw = (record.get("fields") or {}).get(field_name)
    fmap = maps.get(field_name) or {}
    if isinstance(raw, list):
        return " ".join(field_text({"fields": {field_name: v}}, field_name, maps) for v in raw).strip()
    text = normalize_text(raw)
    return fmap.get(text, fmap.get(text.lower(), text)).strip()


FREE_MARKERS = {"免费", "白嫖"}
SAFE_REMOVE_BRACKETS = {"免费", "白嫖", "摩多摩多"}
KEEP_BRACKET_PATTERNS = [
    r"[A-DＡ-Ｄ]款",
    r"正比|Q版|q版",
    r"\d+\s*mm|\d+\s*cm",
    r"盲盒|盲抽|套组",
    r"亚克力|立牌|挂件|徽章|色纸|摆件|透卡|吧唧|拍立得|明信片|卡",
]


def standardize_name(raw_name):
    name = normalize_text(raw_name)
    remarks = []
    uncertain = []
    is_free = False

    def handle_bracket(match):
        nonlocal is_free
        content = match.group(1) or ""
        c = content.strip()
        if c in SAFE_REMOVE_BRACKETS:
            remarks.append(f"原名称含{c}")
            if c in FREE_MARKERS:
                is_free = True
            return ""
        if any(re.search(pat, c) for pat in KEEP_BRACKET_PATTERNS):
            return match.group(0)
        uncertain.append(c)
        return match.group(0)

    name = re.sub(r"[（(]([^（）()]+)[）)]", handle_bracket, name)
    for marker in FREE_MARKERS:
        if marker in name:
            is_free = True
            remarks.append(f"原名称含{marker}")
            name = name.replace(marker, "")
    name = re.sub(r"[（(]\s*[）)]", "", name)
    suffix = re.search(r"(?<!\d)([1-9]\d?)$", name.strip())
    if suffix:
        remarks.append(f"原名称含后缀{suffix.group(1)}")
        name = name[: suffix.start()].strip()
    name = re.sub(r"\s+", " ", name).strip(" -_｜|")
    remarks = list(dict.fromkeys([r for r in remarks if r]))
    uncertain = list(dict.fromkeys([u for u in uncertain if u]))
    return name, remarks, uncertain, is_free


def find_table(tables, preferred_names, fallback_id=None):
    for name in preferred_names:
        for table in tables:
            if table.get("name") == name:
                return table
    if fallback_id:
        for table in tables:
            if table.get("table_id") == fallback_id:
                return table
    lowered = [(t.get("name") or "").lower() for t in tables]
    for idx, lname in enumerate(lowered):
        if any(key in lname for key in preferred_names):
            return tables[idx]
    return None


def find_field(fields, candidates, required=True):
    for c in candidates:
        for f in fields:
            if f.get("field_name") == c:
                return f.get("field_name")
    for c in candidates:
        for f in fields:
            if c in (f.get("field_name") or ""):
                return f.get("field_name")
    if required:
        raise RuntimeError(f"找不到字段：{candidates}；当前字段：{[f.get('field_name') for f in fields]}")
    return None


def ensure_field(token, app_token, table_id, fields, field_name, field_type, property_=None):
    existing = next((f for f in fields if f.get("field_name") == field_name), None)
    if existing:
        return existing
    body = {"field_name": field_name, "type": field_type}
    if property_:
        body["property"] = property_
    data = request_json("POST", f"/bitable/v1/apps/{app_token}/tables/{table_id}/fields", token=token, body=body)
    field = data.get("field") or data
    fields.append(field)
    print(f"已新增字段：{field_name}")
    return field


def batch_update(token, app_token, table_id, updates, chunk_size=500):
    for start in range(0, len(updates), chunk_size):
        chunk = updates[start : start + chunk_size]
        request_json(
            "POST",
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/records/batch_update",
            token=token,
            body={"records": chunk},
        )
        print(f"已更新 {min(start + chunk_size, len(updates))}/{len(updates)}")


def backup_tables(token, app_token, out_dir):
    tables = all_pages(f"/bitable/v1/apps/{app_token}/tables?page_size=100", token)
    backup = {"created_at": dt.datetime.now().isoformat(timespec="seconds"), "tables": []}
    for table in tables:
        table_id = table["table_id"]
        fields = all_pages(f"/bitable/v1/apps/{app_token}/tables/{table_id}/fields?page_size=100", token)
        records = all_pages(f"/bitable/v1/apps/{app_token}/tables/{table_id}/records?page_size=500", token)
        backup["tables"].append({"table": table, "fields": fields, "records": records})
        print(f"备份：{table.get('name')} fields={len(fields)} records={len(records)}")
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"feishu_backup_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(backup, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"备份文件：{path}")
    return tables, path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--app-id", default=os.getenv("FEISHU_APP_ID", "cli_a9058b3df6389ccb"))
    parser.add_argument("--app-secret", default=os.getenv("FEISHU_APP_SECRET"))
    parser.add_argument("--app-secret-file", default=os.getenv("FEISHU_APP_SECRET_FILE", "data/secrets/feishu_app_secret.txt"))
    parser.add_argument("--tenant-token", default=os.getenv("FEISHU_TENANT_TOKEN"))
    parser.add_argument("--tenant-token-file", default=os.getenv("FEISHU_TENANT_TOKEN_FILE", "data/secrets/feishu_tenant_access_token.txt"))
    parser.add_argument("--app-token", default=APP_TOKEN)
    parser.add_argument("--backup-only", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    if not args.tenant_token and args.tenant_token_file and Path(args.tenant_token_file).exists():
        args.tenant_token = Path(args.tenant_token_file).read_text(encoding="utf-8").strip()
    if not args.app_secret and args.app_secret_file and Path(args.app_secret_file).exists():
        args.app_secret = Path(args.app_secret_file).read_text(encoding="utf-8").strip()
    if not args.tenant_token and not args.app_secret:
        raise RuntimeError("请通过 tenant token 文件/环境变量，或 App Secret 文件/环境变量提供飞书访问凭据。")

    token = args.tenant_token or get_token(args.app_id, args.app_secret)
    backup_dir = Path("data") / "feishu_backups"
    tables, backup_path = backup_tables(token, args.app_token, backup_dir)
    if args.backup_only:
        return

    inbound_table = find_table(tables, ["库存入库管理", "入库明细"], INBOUND_TABLE_ID)
    sku_table = find_table(tables, ["货品库存台账", "SKU", "商品SKU", "商品表", "SKU表"])
    outbound_table = find_table(tables, ["库存出库管理_1", "出库明细", "出库"])
    order_table = find_table(tables, ["订单", "订单管理"])
    print("识别表：", {
        "入库": inbound_table and inbound_table.get("name"),
        "SKU": sku_table and sku_table.get("name"),
        "出库": outbound_table and outbound_table.get("name"),
        "订单": order_table and order_table.get("name"),
    })
    if not inbound_table:
        raise RuntimeError("未找到入库明细/库存入库管理表。")
    if not sku_table:
        raise RuntimeError("未找到 SKU 表，请确认表名包含 SKU 或 商品。")

    inbound_id = inbound_table["table_id"]
    sku_id = sku_table["table_id"]
    inbound_fields = all_pages(f"/bitable/v1/apps/{args.app_token}/tables/{inbound_id}/fields?page_size=100", token)
    sku_fields = all_pages(f"/bitable/v1/apps/{args.app_token}/tables/{sku_id}/fields?page_size=100", token)
    inbound_maps = option_maps(inbound_fields)
    add_lookup_option_maps(inbound_maps, inbound_fields, token, args.app_token)
    sku_maps = option_maps(sku_fields)
    add_lookup_option_maps(sku_maps, sku_fields, token, args.app_token)

    raw_name_field = find_field(inbound_fields, ["商品名称", "货品名称_", "货品名称"])
    activity_field = find_field(inbound_fields, ["活动/快闪店名称", "活动/快闪名称", "活动名称", "快闪店名称"], required=False)
    role_field = find_field(inbound_fields, ["角色"], required=False)
    ip_field = find_field(inbound_fields, ["所属IP", "所属 IP"], required=False)
    date_field = find_field(inbound_fields, ["入库日期", "日期"])
    qty_field = find_field(inbound_fields, ["入库数量", "数量"])
    price_field = find_field(inbound_fields, ["进货价格", "货品单价", "单价"], required=False)

    sku_name_field = find_field(sku_fields, ["商品名称", "货品名称", "标准商品名称", "SKU名称", "名称"])
    sku_activity_field = find_field(sku_fields, ["活动/快闪店名称", "活动/快闪名称", "活动名称", "快闪店名称"], required=False)
    sku_role_field = find_field(sku_fields, ["角色"], required=False)
    sku_ip_field = find_field(sku_fields, ["所属IP", "所属 IP"], required=False)

    if args.apply:
        ensure_field(token, args.app_token, inbound_id, inbound_fields, "标准商品名称", 1)
        ensure_field(token, args.app_token, inbound_id, inbound_fields, "标准SKU", 18, {"multiple": False, "table_id": sku_id})
        ensure_field(token, args.app_token, inbound_id, inbound_fields, "实际单件成本", 2, {"formatter": "0.00"})
        ensure_field(
            token,
            args.app_token,
            inbound_id,
            inbound_fields,
            "成本处理方式",
            3,
            {"options": [{"name": n} for n in ["正常采购", "满赠0成本", "满赠分摊成本", "成本待核对"]]},
        )
        ensure_field(token, args.app_token, inbound_id, inbound_fields, "批次备注", 1)
        # 公式和汇总字段依赖现有出库表关联结构，先不强行创建，避免写入错误公式。

    inbound_records = all_pages(f"/bitable/v1/apps/{args.app_token}/tables/{inbound_id}/records?page_size=500", token)
    sku_records = all_pages(f"/bitable/v1/apps/{args.app_token}/tables/{sku_id}/records?page_size=500", token)

    sku_index = defaultdict(list)
    sku_loose_index = defaultdict(list)
    sku_duplicate_source = defaultdict(list)
    for rec in sku_records:
        sku_name_raw = field_text(rec, sku_name_field, sku_maps)
        sku_name_standard, _, _, _ = standardize_name(sku_name_raw)
        key = (
            sku_name_standard.lower(),
            field_text(rec, sku_activity_field, sku_maps).lower() if sku_activity_field else "",
            field_text(rec, sku_role_field, sku_maps).lower() if sku_role_field else "",
            field_text(rec, sku_ip_field, sku_maps).lower() if sku_ip_field else "",
        )
        sku_index[key].append(rec["record_id"])
        sku_duplicate_source[key].append({"record_id": rec["record_id"], "raw": sku_name_raw, "standard": sku_name_standard})
        loose_key = (
            sku_name_standard.lower(),
            field_text(rec, sku_activity_field, sku_maps).lower() if sku_activity_field else "",
            field_text(rec, sku_role_field, sku_maps).lower() if sku_role_field else "",
        )
        sku_loose_index[loose_key].append(rec["record_id"])

    updates = []
    duplicate_groups = defaultdict(list)
    uncertain_names = []
    free_records = []
    bad_costs = []
    no_sku = []
    ambiguous_sku = []

    for rec in inbound_records:
        fields = rec.get("fields") or {}
        raw_name = field_text(rec, raw_name_field, inbound_maps)
        standard, remarks, uncertain, is_free = standardize_name(raw_name)
        activity = field_text(rec, activity_field, inbound_maps).lower() if activity_field else ""
        role = field_text(rec, role_field, inbound_maps).lower() if role_field else ""
        ip = field_text(rec, ip_field, inbound_maps).lower() if ip_field else ""
        cost = normalize_number(fields.get(price_field)) if price_field else None
        if is_free:
            cost = 0.0
            free_records.append({"record_id": rec["record_id"], "raw": raw_name, "standard": standard})
        if cost is None or cost < 0:
            bad_costs.append({"record_id": rec["record_id"], "raw": raw_name, "cost": normalize_text(fields.get(price_field)) if price_field else ""})
        if uncertain:
            uncertain_names.append({"record_id": rec["record_id"], "raw": raw_name, "standard": standard, "uncertain": uncertain})

        key = (standard.lower(), activity, role, ip)
        duplicate_groups[key].append({"record_id": rec["record_id"], "raw": raw_name, "standard": standard})
        linked_skus = sku_index.get(key) or []
        if not linked_skus:
            loose_key = (standard.lower(), activity, role)
            linked_skus = sku_loose_index.get(loose_key) or []
        if not linked_skus:
            no_sku.append({"record_id": rec["record_id"], "raw": raw_name, "standard": standard, "key": key})
        elif len(linked_skus) > 1:
            ambiguous_sku.append({"record_id": rec["record_id"], "raw": raw_name, "standard": standard, "sku_record_ids": linked_skus})

        if args.apply:
            batch_note = "；".join(remarks)
            mode = "满赠0成本" if is_free else ("正常采购" if cost is not None else "成本待核对")
            update_fields = {
                "标准商品名称": standard,
                "实际单件成本": cost if cost is not None else None,
                "成本处理方式": mode,
                "批次备注": batch_note,
            }
            if len(linked_skus) == 1:
                update_fields["标准SKU"] = [linked_skus[0]]
            updates.append({"record_id": rec["record_id"], "fields": update_fields})

    suspicious = []
    for key, items in duplicate_groups.items():
        raw_names = sorted({i["raw"] for i in items})
        if len(raw_names) > 1:
            suspicious.append({"key": key, "count": len(items), "raw_names": raw_names[:20]})

    sku_suspicious = []
    for key, items in sku_duplicate_source.items():
        raw_names = sorted({i["raw"] for i in items})
        if len(items) > 1 or len(raw_names) > 1:
            sku_suspicious.append(
                {
                    "key": key,
                    "sku_count": len(items),
                    "raw_names": raw_names[:20],
                    "record_ids": [i["record_id"] for i in items[:20]],
                }
            )

    report = {
        "backup": str(backup_path),
        "tables": {
            "inbound": inbound_table.get("name"),
            "sku": sku_table.get("name"),
            "outbound": outbound_table and outbound_table.get("name"),
            "order": order_table and order_table.get("name"),
        },
        "counts": {
            "inbound_records": len(inbound_records),
            "sku_records": len(sku_records),
            "auto_standardized_records": len(inbound_records),
            "suspicious_duplicate_groups": len(suspicious),
            "suspicious_duplicate_sku_groups": len(sku_suspicious),
            "uncertain_names": len(uncertain_names),
            "free_records": len(free_records),
            "bad_costs": len(bad_costs),
            "inbound_without_matching_sku": len(no_sku),
            "inbound_with_ambiguous_sku": len(ambiguous_sku),
        },
        "suspicious_inbound_duplicate_groups": suspicious[:200],
        "suspicious_duplicate_sku_groups": sku_suspicious[:200],
        "uncertain_names": uncertain_names[:200],
        "free_records": free_records[:200],
        "bad_costs": bad_costs[:200],
        "inbound_without_matching_sku": no_sku[:200],
        "inbound_with_ambiguous_sku": ambiguous_sku[:200],
    }
    report_path = backup_dir / f"sku_migration_report_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"报告文件：{report_path}")
    print(json.dumps(report["counts"], ensure_ascii=False, indent=2))

    if args.apply and updates:
        batch_update(token, args.app_token, inbound_id, updates)
        print(f"已填充入库明细标准化字段：{len(updates)} 条")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
