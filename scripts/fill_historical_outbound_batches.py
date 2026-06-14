import argparse
import csv
import datetime as dt
import json
import re
import sys
import urllib.request
from collections import defaultdict, deque
from pathlib import Path


BASE_URL = "https://open.feishu.cn/open-apis"
APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND = "tblVxO6jdNT9Q25Z"
OUTBOUND = "tblYdrsbDiXLrkhy"
SKU = "tblEuHjWUyEMAlmP"


def request_json(method, path, token, body=None):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        f"{BASE_URL}{path}",
        data=data,
        method=method,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"},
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


def option_maps(fields):
    maps = {}
    for field in fields:
        name = field.get("field_name")
        options = (field.get("property") or {}).get("options") or []
        m = {}
        for opt in options:
            if opt.get("id") and opt.get("name"):
                m[opt["id"]] = opt["name"]
                m[opt["id"].lower()] = opt["name"]
        if name and m:
            maps[name] = m
    return maps


def add_lookup_option_maps(maps, fields, token):
    for field in fields:
        name = field.get("field_name")
        prop = field.get("property") or {}
        target_table = prop.get("target_table") or (prop.get("filter_info") or {}).get("target_table")
        target_field = prop.get("target_field")
        if not name or not target_table or not target_field:
            continue
        target_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{target_table}/fields?page_size=100", token)
        source = next((f for f in target_fields if f.get("field_id") == target_field or f.get("field_name") == target_field), None)
        if not source:
            continue
        sm = option_maps([source])
        if sm:
            maps[name] = next(iter(sm.values()))


def text_value(value):
    if value is None:
        return ""
    if isinstance(value, list):
        return " ".join(text_value(v) for v in value).strip()
    if isinstance(value, dict):
        for k in ("text", "name", "value", "number"):
            if k in value:
                return text_value(value[k])
        return json.dumps(value, ensure_ascii=False)
    return str(value).strip()


def field_text(record, field_name, maps):
    raw = (record.get("fields") or {}).get(field_name)
    fmap = maps.get(field_name) or {}
    if isinstance(raw, list):
        return " ".join(field_text({"fields": {field_name: v}}, field_name, maps) for v in raw).strip()
    text = text_value(raw)
    return fmap.get(text, fmap.get(text.lower(), text)).strip()


def link_ids(value):
    ids = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                ids.extend(item.get("record_ids") or [])
    elif isinstance(value, dict):
        ids.extend(value.get("record_ids") or [])
    return ids


def num(value):
    if value is None or value == "":
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, list) and value:
        return num(value[0])
    if isinstance(value, dict):
        for k in ("value", "text", "number"):
            if k in value:
                return num(value[k])
    try:
        return float(str(value).replace(",", "").replace("¥", "").replace("￥", "").strip())
    except ValueError:
        return 0.0


def date_value(value):
    if value is None or value == "":
        return "1900-01-01"
    if isinstance(value, list) and value:
        return date_value(value[0])
    raw = text_value(value)
    if raw.isdigit() and len(raw) == 13:
        return dt.datetime.fromtimestamp(int(raw) / 1000).strftime("%Y-%m-%d")
    if raw.isdigit() and len(raw) == 10:
        return dt.datetime.fromtimestamp(int(raw)).strftime("%Y-%m-%d")
    if re.match(r"^\d+(\.\d+)?E\+\d+$", raw, re.I):
        return dt.datetime.fromtimestamp(float(raw) / 1000).strftime("%Y-%m-%d")
    return raw[:10]


def norm(s):
    return re.sub(r"\s+", "", (s or "").lower())


def batch_update(token, updates, chunk_size=500):
    for start in range(0, len(updates), chunk_size):
        chunk = updates[start : start + chunk_size]
        request_json(
            "POST",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records/batch_update",
            token,
            {"records": chunk},
        )
        print(f"已填充出库批次 {min(start + chunk_size, len(updates))}/{len(updates)}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--allow-after-out-date", action="store_true")
    args = parser.parse_args()
    token = Path("data/secrets/feishu_tenant_access_token.txt").read_text(encoding="utf-8").strip()

    inbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/fields?page_size=100", token)
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100", token)
    sku_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU}/fields?page_size=100", token)
    inbound_maps = option_maps(inbound_fields)
    outbound_maps = option_maps(outbound_fields)
    sku_maps = option_maps(sku_fields)
    add_lookup_option_maps(inbound_maps, inbound_fields, token)
    add_lookup_option_maps(outbound_maps, outbound_fields, token)
    add_lookup_option_maps(sku_maps, sku_fields, token)

    inbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500", token)
    outbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500", token)
    sku_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU}/records?page_size=500", token)

    sku_by_id = {}
    sku_key_to_ids = defaultdict(list)
    for sku in sku_records:
        sid = sku["record_id"]
        status = field_text(sku, "SKU状态", sku_maps)
        if status == "已合并停用":
            continue
        name = field_text(sku, "货品名称", sku_maps)
        activity = field_text(sku, "活动/快闪店名称", sku_maps)
        role = field_text(sku, "角色", sku_maps)
        sku_by_id[sid] = {"name": name, "activity": activity, "role": role}
        sku_key_to_ids[(norm(name), norm(activity), norm(role))].append(sid)
        sku_key_to_ids[(norm(name), norm(activity), "")].append(sid)

    inbound_batches = defaultdict(deque)
    skipped_inbound = []
    for rec in inbound_records:
        f = rec.get("fields") or {}
        sku_ids = link_ids(f.get("标准SKU"))
        if not sku_ids:
            skipped_inbound.append(rec["record_id"])
            continue
        qty = num(f.get("入库数量"))
        if qty <= 0:
            continue
        batch = {
            "record_id": rec["record_id"],
            "sku_id": sku_ids[0],
            "date": date_value(f.get("入库日期")),
            "remaining": qty,
            "qty": qty,
            "name": field_text(rec, "标准商品名称", inbound_maps),
            "cost": num(f.get("实际单件成本")),
        }
        inbound_batches[sku_ids[0]].append(batch)
    for batches in inbound_batches.values():
        batches = deque(sorted(batches, key=lambda b: (b["date"], b["record_id"])))

    # Need assignment to mutate sorted deques.
    inbound_batches = {sid: deque(sorted(list(batches), key=lambda b: (b["date"], b["record_id"]))) for sid, batches in inbound_batches.items()}

    assignments = []
    exceptions = []
    already_has_batch = 0
    for out in sorted(outbound_records, key=lambda r: (date_value((r.get("fields") or {}).get("出库日期")), r["record_id"])):
        f = out.get("fields") or {}
        if link_ids(f.get("出库批次")):
            already_has_batch += 1
            continue
        qty = num(f.get("出库数量"))
        if qty <= 0:
            exceptions.append({"record_id": out["record_id"], "reason": "出库数量为空或<=0"})
            continue
        out_date = date_value(f.get("出库日期"))
        name = field_text(out, "商品名称", outbound_maps)
        activity = field_text(out, "活动/快闪店名称", outbound_maps)
        role = field_text(out, "角色", outbound_maps)
        candidate_skus = []
        for key in [(norm(name), norm(activity), norm(role)), (norm(name), norm(activity), "")]:
            candidate_skus.extend(sku_key_to_ids.get(key) or [])
        candidate_skus = list(dict.fromkeys(candidate_skus))
        if not candidate_skus:
            exceptions.append({"record_id": out["record_id"], "reason": "找不到标准SKU", "name": name, "activity": activity, "role": role})
            continue
        if len(candidate_skus) > 1:
            exceptions.append({"record_id": out["record_id"], "reason": "匹配到多个标准SKU", "name": name, "activity": activity, "role": role, "sku_ids": ",".join(candidate_skus)})
            continue
        sku_id = candidate_skus[0]
        batches = inbound_batches.get(sku_id) or deque()
        selected = None
        for batch in batches:
            if batch["remaining"] >= qty and (args.allow_after_out_date or batch["date"] <= out_date):
                selected = batch
                break
        if not selected:
            exceptions.append({"record_id": out["record_id"], "reason": "无足量可用入库批次", "sku_id": sku_id, "name": name, "out_date": out_date, "qty": qty})
            continue
        selected["remaining"] -= qty
        assignments.append(
            {
                "record_id": out["record_id"],
                "batch_id": selected["record_id"],
                "sku_id": sku_id,
                "qty": qty,
                "out_date": out_date,
                "batch_date": selected["date"],
                "name": name,
                "activity": activity,
                "role": role,
            }
        )

    out_dir = Path("data/feishu_backups")
    assign_path = out_dir / "historical_outbound_batch_assignments.csv"
    exception_path = out_dir / "historical_outbound_batch_exceptions.csv"
    with assign_path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=list(assignments[0].keys()) if assignments else ["record_id"])
        writer.writeheader()
        writer.writerows(assignments)
    with exception_path.open("w", encoding="utf-8-sig", newline="") as fp:
        fieldnames = sorted({k for e in exceptions for k in e.keys()}) or ["record_id"]
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(exceptions)

    print(json.dumps({
        "outbound_total": len(outbound_records),
        "already_has_batch": already_has_batch,
        "assignments": len(assignments),
        "exceptions": len(exceptions),
        "skipped_inbound_without_standard_sku": len(skipped_inbound),
        "assignments_csv": str(assign_path),
        "exceptions_csv": str(exception_path),
        "apply": args.apply,
    }, ensure_ascii=False, indent=2))

    if args.apply and assignments:
        updates = [{"record_id": a["record_id"], "fields": {"出库批次": [a["batch_id"]]}} for a in assignments]
        batch_update(token, updates)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
