import csv
import json
import re
import sys
import urllib.request
from pathlib import Path


BASE_URL = "https://open.feishu.cn/open-apis"
APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND = "tblVxO6jdNT9Q25Z"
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
        opts = (field.get("property") or {}).get("options") or []
        m = {}
        for opt in opts:
            if opt.get("id") and opt.get("name"):
                m[opt["id"]] = opt["name"]
                m[opt["id"].lower()] = opt["name"]
        if name and m:
            maps[name] = m
    return maps


def add_lookup_option_maps(maps, fields, token, table_id):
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
        for key in ("text", "name", "value", "number"):
            if key in value:
                return text_value(value[key])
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


def norm(s):
    return re.sub(r"\s+", "", (s or "").lower().replace("（", "(").replace("）", ")"))


def score_candidate(inbound, sku):
    score = 0
    reasons = []
    if inbound["standard_name"] and norm(inbound["standard_name"]) == norm(sku["name"]):
        score += 100
        reasons.append("标准名完全一致")
    elif inbound["standard_name"] and (norm(inbound["standard_name"]) in norm(sku["name"]) or norm(sku["name"]) in norm(inbound["standard_name"])):
        score += 60
        reasons.append("标准名包含匹配")
    if inbound["activity"] and inbound["activity"] == sku["activity"]:
        score += 25
        reasons.append("活动一致")
    if inbound["role"] and inbound["role"] == sku["role"]:
        score += 20
        reasons.append("角色一致")
    if inbound["ip"] and inbound["ip"] == sku["ip"]:
        score += 15
        reasons.append("IP一致")
    if sku["status"] == "已合并停用":
        score -= 80
        reasons.append("候选SKU已停用")
    return score, "；".join(reasons)


def main():
    token = Path("data/secrets/feishu_tenant_access_token.txt").read_text(encoding="utf-8").strip()
    inbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/fields?page_size=100", token)
    sku_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU}/fields?page_size=100", token)
    inbound_maps = option_maps(inbound_fields)
    sku_maps = option_maps(sku_fields)
    add_lookup_option_maps(inbound_maps, inbound_fields, token, INBOUND)
    add_lookup_option_maps(sku_maps, sku_fields, token, SKU)
    inbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/records?page_size=500", token)
    sku_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU}/records?page_size=500", token)

    skus = []
    for rec in sku_records:
        skus.append(
            {
                "record_id": rec["record_id"],
                "name": field_text(rec, "货品名称", sku_maps),
                "activity": field_text(rec, "活动/快闪店名称", sku_maps),
                "role": field_text(rec, "角色", sku_maps),
                "ip": field_text(rec, "所属IP", sku_maps),
                "status": field_text(rec, "SKU状态", sku_maps),
            }
        )

    rows = []
    for rec in inbound_records:
        f = rec.get("fields") or {}
        if link_ids(f.get("标准SKU")):
            continue
        inbound = {
            "record_id": rec["record_id"],
            "inbound_id": text_value(f.get("入库ID")),
            "raw_name": field_text(rec, "货品名称_", inbound_maps) or field_text(rec, "货品名称", inbound_maps),
            "standard_name": field_text(rec, "标准商品名称", inbound_maps),
            "activity": field_text(rec, "活动/快闪店名称", inbound_maps),
            "role": field_text(rec, "角色", inbound_maps),
            "ip": field_text(rec, "所属IP", inbound_maps),
            "date": text_value(f.get("入库日期")),
            "cost": text_value(f.get("实际单件成本")),
        }
        scored = []
        for sku in skus:
            score, reason = score_candidate(inbound, sku)
            if score > 0:
                scored.append((score, reason, sku))
        scored.sort(key=lambda x: x[0], reverse=True)
        best = scored[0] if scored else (0, "", {})
        second = scored[1] if len(scored) > 1 else (0, "", {})
        decision = "accept" if best[0] >= 140 and best[0] - second[0] >= 20 else "review"
        rows.append(
            {
                **inbound,
                "recommended_sku_record_id": best[2].get("record_id", ""),
                "recommended_sku_name": best[2].get("name", ""),
                "recommended_score": best[0],
                "recommend_reason": best[1],
                "second_sku_record_id": second[2].get("record_id", ""),
                "second_sku_name": second[2].get("name", ""),
                "second_score": second[0],
                "decision": decision,
                "final_sku_record_id": best[2].get("record_id", "") if decision == "accept" else "",
                "note": "",
            }
        )

    out = Path("data/feishu_backups/missing_inbound_standard_sku_recommendations.csv")
    with out.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=list(rows[0].keys()) if rows else ["record_id"])
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps({"output": str(out), "rows": len(rows), "auto_accept": sum(1 for r in rows if r["decision"] == "accept"), "review": sum(1 for r in rows if r["decision"] == "review")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
