import argparse
import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request


BASE_URL = "https://open.feishu.cn/open-apis"
DEFAULT_APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
DEFAULT_INVENTORY_TABLE_ID = "tblVxO6jdNT9Q25Z"


def request_json(method, path, token=None, body=None):
    data = None
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(
        f"{BASE_URL}{path}",
        data=data,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc

    if payload.get("code") != 0:
        raise RuntimeError(
            f"Feishu API failed: {method} {path} "
            f"code={payload.get('code')} msg={payload.get('msg')}"
        )
    return payload.get("data") or {}


def get_tenant_token(app_id, app_secret):
    data = request_json(
        "POST",
        "/auth/v3/tenant_access_token/internal",
        body={"app_id": app_id, "app_secret": app_secret},
    )
    token = data.get("tenant_access_token")
    if not token:
        raise RuntimeError("tenant_access_token missing from Feishu response")
    return token


def get_all_pages(path, token):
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
        return " ".join(normalize_text(item) for item in value).strip()
    if isinstance(value, dict):
        for key in ("text", "name", "value"):
            if key in value:
                return normalize_text(value[key])
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value).strip()


def build_option_maps(fields):
    option_maps = {}
    for field in fields:
        field_name = field.get("field_name")
        options = (field.get("property") or {}).get("options") or []
        if not field_name or not options:
            continue

        mapping = {}
        for option in options:
            option_id = option.get("id")
            option_name = option.get("name")
            if option_id and option_name:
                mapping[str(option_id)] = str(option_name)
                mapping[str(option_id).lower()] = str(option_name)
        if mapping:
            option_maps[field_name] = mapping
    return option_maps


def add_lookup_option_maps(option_maps, fields, token, app_token):
    for field in fields:
        field_name = field.get("field_name")
        prop = field.get("property") or {}
        target_table = prop.get("target_table") or (prop.get("filter_info") or {}).get("target_table")
        target_field = prop.get("target_field")
        if not field_name or not target_table or not target_field:
            continue

        target_fields = get_all_pages(
            f"/bitable/v1/apps/{app_token}/tables/{target_table}/fields?page_size=100",
            token,
        )
        source_field = next(
            (
                target
                for target in target_fields
                if target.get("field_id") == target_field
                or target.get("field_name") == target_field
            ),
            None,
        )
        if not source_field:
            continue

        options = (source_field.get("property") or {}).get("options") or []
        mapping = {}
        for option in options:
            option_id = option.get("id")
            option_name = option.get("name")
            if option_id and option_name:
                mapping[str(option_id)] = str(option_name)
                mapping[str(option_id).lower()] = str(option_name)
        if mapping:
            option_maps[field_name] = mapping


def normalize_field_text(value, field_name, option_maps):
    field_options = option_maps.get(field_name) or {}
    if isinstance(value, list):
        return " ".join(
            normalize_field_text(item, field_name, option_maps) for item in value
        ).strip()
    raw = normalize_text(value)
    return field_options.get(raw, field_options.get(raw.lower(), raw)).strip()


def resolve_purchase_matches(ip, date_value, purchase_index, purchase_by_date):
    exact_key = f"{ip}|{date_value}"
    if exact_key in purchase_index:
        return purchase_index[exact_key], "exact", []

    candidates = []
    for purchase_ip, record_ids in purchase_by_date.get(date_value, {}).items():
        if ip and purchase_ip and (ip in purchase_ip or purchase_ip in ip):
            candidates.append((purchase_ip, record_ids))

    if len(candidates) == 1:
        return candidates[0][1], "contains", []
    if len(candidates) > 1:
        return [], "ambiguous", [candidate[0] for candidate in candidates]
    return [], "unmatched", []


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

    try:
        return dt.datetime.fromisoformat(raw.replace("/", "-")).strftime("%Y-%m-%d")
    except ValueError:
        return raw


def find_field_name(fields, candidates, purpose):
    by_exact = {field.get("field_name"): field for field in fields}
    for candidate in candidates:
        if candidate in by_exact:
            return candidate

    for candidate in candidates:
        for field in fields:
            name = field.get("field_name") or ""
            if candidate in name:
                return name

    available = ", ".join(field.get("field_name", "") for field in fields)
    raise RuntimeError(
        f"找不到{purpose}字段。候选：{', '.join(candidates)}；当前字段：{available}"
    )


def find_table(tables, name, fallback_id=None):
    for table in tables:
        if table.get("name") == name:
            return table
    if fallback_id:
        for table in tables:
            if table.get("table_id") == fallback_id:
                return table
    return None


def find_link_field(fields, target_table_id, link_field_name):
    for field in fields:
        prop = field.get("property") or {}
        name = field.get("field_name") or ""
        field_type = field.get("type")
        if (
            field_type == 18
            and prop.get("table_id") == target_table_id
            and (name == link_field_name or "采购" in name)
        ):
            return field
    return None


def find_duplex_link_field(fields, target_table_id, link_field_name):
    for field in fields:
        prop = field.get("property") or {}
        name = field.get("field_name") or ""
        field_type = field.get("type")
        if (
            field_type == 21
            and prop.get("table_id") == target_table_id
            and (name == link_field_name or "采购" in name)
        ):
            return field
    return None


def create_link_field(token, app_token, inventory_table_id, purchase_table_id, field_name):
    data = request_json(
        "POST",
        f"/bitable/v1/apps/{app_token}/tables/{inventory_table_id}/fields",
        token=token,
        body={
            "field_name": field_name,
            "type": 18,
            "property": {"multiple": True, "table_id": purchase_table_id},
        },
    )
    return data.get("field") or data


def update_record_link(token, app_token, table_id, record_id, field_name, linked_record_ids):
    request_json(
        "PUT",
        f"/bitable/v1/apps/{app_token}/tables/{table_id}/records/{record_id}",
        token=token,
        body={"fields": {field_name: linked_record_ids}},
    )


def batch_update_record_links(token, app_token, table_id, field_name, updates, chunk_size=500):
    for start in range(0, len(updates), chunk_size):
        chunk = updates[start : start + chunk_size]
        request_json(
            "POST",
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/records/batch_update",
            token=token,
            body={
                "records": [
                    {
                        "record_id": item["record_id"],
                        "fields": {field_name: item["purchase_record_ids"]},
                    }
                    for item in chunk
                ]
            },
        )
        print(f"已回写 {min(start + chunk_size, len(updates))}/{len(updates)}")


def main():
    parser = argparse.ArgumentParser(
        description="Link Feishu Bitable inventory inbound records to purchase records by IP and date."
    )
    parser.add_argument("--app-id", default=os.getenv("FEISHU_APP_ID"))
    parser.add_argument("--app-secret", default=os.getenv("FEISHU_APP_SECRET"))
    parser.add_argument("--tenant-token", default=os.getenv("FEISHU_TENANT_TOKEN"))
    parser.add_argument("--app-token", default=DEFAULT_APP_TOKEN)
    parser.add_argument("--inventory-table-name", default="库存入库管理")
    parser.add_argument("--purchase-table-name", default="采购记录")
    parser.add_argument("--link-field-name", default="关联采购记录")
    parser.add_argument("--inventory-ip-field")
    parser.add_argument("--purchase-ip-field")
    parser.add_argument("--inventory-date-field")
    parser.add_argument("--purchase-date-field")
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--apply", action="store_true", help="Actually create/update Feishu records.")
    args = parser.parse_args()

    if not args.tenant_token and (not args.app_id or not args.app_secret):
        raise RuntimeError(
            "Please pass --tenant-token, or pass --app-id/--app-secret, "
            "or set FEISHU_TENANT_TOKEN / FEISHU_APP_ID / FEISHU_APP_SECRET."
        )

    token = args.tenant_token or get_tenant_token(args.app_id, args.app_secret)
    tables = get_all_pages(f"/bitable/v1/apps/{args.app_token}/tables?page_size=100", token)
    inventory_table = find_table(tables, args.inventory_table_name, DEFAULT_INVENTORY_TABLE_ID)
    purchase_table = find_table(tables, args.purchase_table_name)
    if not inventory_table:
        raise RuntimeError(f"找不到表：{args.inventory_table_name}")
    if not purchase_table:
        raise RuntimeError(f"找不到表：{args.purchase_table_name}")

    inventory_table_id = inventory_table["table_id"]
    purchase_table_id = purchase_table["table_id"]
    inventory_fields = get_all_pages(
        f"/bitable/v1/apps/{args.app_token}/tables/{inventory_table_id}/fields?page_size=100",
        token,
    )
    purchase_fields = get_all_pages(
        f"/bitable/v1/apps/{args.app_token}/tables/{purchase_table_id}/fields?page_size=100",
        token,
    )
    inventory_option_maps = build_option_maps(inventory_fields)
    purchase_option_maps = build_option_maps(purchase_fields)
    add_lookup_option_maps(inventory_option_maps, inventory_fields, token, args.app_token)
    add_lookup_option_maps(purchase_option_maps, purchase_fields, token, args.app_token)

    inventory_ip_field = args.inventory_ip_field or find_field_name(
        inventory_fields,
        ["活动/快闪店名称", "活动名称", "快闪店名称", "所属IP", "所属 IP", "所属的IP", "IP", "ip"],
        "库存表活动/快闪店名称",
    )
    purchase_ip_field = args.purchase_ip_field or find_field_name(
        purchase_fields,
        ["活动/快闪店名称", "活动名称", "快闪店名称", "所属IP", "所属 IP", "所属的IP", "IP", "ip"],
        "采购表活动/快闪店名称",
    )
    inventory_date_field = args.inventory_date_field or find_field_name(
        inventory_fields, ["日期", "入库日期", "入库时间", "创建日期", "时间"], "库存表日期"
    )
    purchase_date_field = args.purchase_date_field or find_field_name(
        purchase_fields, ["日期", "采购日期", "采购时间", "下单日期", "购买日期", "时间"], "采购表日期"
    )

    if args.debug:
        selected_inventory_fields = [
            field
            for field in inventory_fields
            if field.get("field_name") in {inventory_ip_field, inventory_date_field}
        ]
        selected_purchase_fields = [
            field
            for field in purchase_fields
            if field.get("field_name") in {purchase_ip_field, purchase_date_field}
        ]
        print("DEBUG inventory selected fields:")
        print(json.dumps(selected_inventory_fields, ensure_ascii=False, indent=2))
        print("DEBUG purchase selected fields:")
        print(json.dumps(selected_purchase_fields, ensure_ascii=False, indent=2))
        print(
            "DEBUG option map sizes: "
            f"inventory={len(inventory_option_maps.get(inventory_ip_field) or {})}, "
            f"purchase={len(purchase_option_maps.get(purchase_ip_field) or {})}"
        )

    duplex_link_field = find_duplex_link_field(inventory_fields, purchase_table_id, args.link_field_name)
    if duplex_link_field:
        print(
            f"检测到已有双向关联字段“{duplex_link_field.get('field_name')}”，"
            "飞书 API 暂不支持写入该字段；将改用单向关联字段。"
        )

    link_field = find_link_field(inventory_fields, purchase_table_id, args.link_field_name)
    if not link_field:
        if args.apply:
            link_field = create_link_field(
                token,
                args.app_token,
                inventory_table_id,
                purchase_table_id,
                args.link_field_name,
            )
            print(f"已创建关联字段：{link_field.get('field_name', args.link_field_name)}")
        else:
            link_field = {"field_name": args.link_field_name, "type": 18}
            print(
                f"DRY-RUN: 将在“{inventory_table['name']}”新建单向关联字段"
                f"“{args.link_field_name}”，指向“{purchase_table['name']}”。"
            )

    inventory_records = get_all_pages(
        f"/bitable/v1/apps/{args.app_token}/tables/{inventory_table_id}/records?page_size=500",
        token,
    )
    purchase_records = get_all_pages(
        f"/bitable/v1/apps/{args.app_token}/tables/{purchase_table_id}/records?page_size=500",
        token,
    )

    purchase_index = {}
    purchase_by_date = {}
    for record in purchase_records:
        fields = record.get("fields") or {}
        ip = normalize_field_text(
            fields.get(purchase_ip_field), purchase_ip_field, purchase_option_maps
        ).lower()
        date_value = normalize_date(fields.get(purchase_date_field))
        if not ip or not date_value:
            continue
        purchase_index.setdefault(f"{ip}|{date_value}", []).append(record["record_id"])
        purchase_by_date.setdefault(date_value, {}).setdefault(ip, []).append(record["record_id"])

    if args.debug:
        print("DEBUG purchase sample keys:")
        for key, record_ids in list(purchase_index.items())[:20]:
            print(f"  PURCHASE key={key} records={','.join(record_ids[:3])}")

    updates = []
    unmatched = []
    ambiguous = []
    match_mode_counts = {"exact": 0, "contains": 0}
    inventory_debug_samples = []
    for record in inventory_records:
        fields = record.get("fields") or {}
        raw_ip = fields.get(inventory_ip_field)
        ip = normalize_field_text(
            raw_ip, inventory_ip_field, inventory_option_maps
        ).lower()
        date_value = normalize_date(fields.get(inventory_date_field))
        if not ip or not date_value:
            continue
        purchase_record_ids, match_mode, ambiguous_names = resolve_purchase_matches(
            ip, date_value, purchase_index, purchase_by_date
        )
        if args.debug and len(inventory_debug_samples) < 20:
            inventory_debug_samples.append(
                {
                    "record_id": record["record_id"],
                    "raw_ip": raw_ip,
                    "normalized_ip": ip,
                    "date": date_value,
                    "match_mode": match_mode,
                    "ambiguous_names": ambiguous_names,
                }
            )
        if purchase_record_ids:
            match_mode_counts[match_mode] = match_mode_counts.get(match_mode, 0) + 1
            updates.append(
                {
                    "record_id": record["record_id"],
                    "ip": ip,
                    "date": date_value,
                    "purchase_record_ids": purchase_record_ids,
                    "match_mode": match_mode,
                }
            )
        elif match_mode == "ambiguous":
            ambiguous.append(
                {
                    "record_id": record["record_id"],
                    "ip": ip,
                    "date": date_value,
                    "candidates": ambiguous_names,
                }
            )
        else:
            unmatched.append({"record_id": record["record_id"], "ip": ip, "date": date_value})

    if args.debug:
        print("DEBUG inventory sample keys:")
        for item in inventory_debug_samples:
            print(
                f"  INVENTORY record={item['record_id']} raw_ip={item['raw_ip']} "
                f"normalized_ip={item['normalized_ip']} date={item['date']} "
                f"match_mode={item['match_mode']} "
                f"ambiguous={','.join(item['ambiguous_names'])}"
            )

    print(f"表：库存={inventory_table['name']}；采购={purchase_table['name']}")
    print(
        "匹配字段："
        f"库存[{inventory_ip_field} + {inventory_date_field}] -> "
        f"采购[{purchase_ip_field} + {purchase_date_field}]"
    )
    print(f"库存记录：{len(inventory_records)}；采购记录：{len(purchase_records)}")
    print(
        f"可关联库存记录：{len(updates)}；歧义库存记录：{len(ambiguous)}；"
        f"未匹配库存记录：{len(unmatched)}"
    )
    print(
        "匹配方式："
        f"精确={match_mode_counts.get('exact', 0)}；"
        f"同日期名称包含={match_mode_counts.get('contains', 0)}"
    )

    if not args.apply:
        print("DRY-RUN: 未写入。确认无误后加 --apply 执行回写。")
        for item in updates[:20]:
            print(
                f"  MATCH inventory={item['record_id']} ip={item['ip']} "
                f"date={item['date']} mode={item['match_mode']} "
                f"purchases={','.join(item['purchase_record_ids'])}"
            )
        if ambiguous:
            print("歧义示例：")
            for item in ambiguous[:20]:
                print(
                    f"  AMBIGUOUS inventory={item['record_id']} ip={item['ip']} "
                    f"date={item['date']} candidates={','.join(item['candidates'])}"
                )
        if unmatched:
            print("未匹配示例：")
            for item in unmatched[:20]:
                print(f"  UNMATCHED inventory={item['record_id']} ip={item['ip']} date={item['date']}")
        return

    link_field_name = link_field.get("field_name") or args.link_field_name
    batch_update_record_links(
        token,
        args.app_token,
        inventory_table_id,
        link_field_name,
        updates,
    )

    print(f"已完成回写：{len(updates)} 条库存入库记录已关联采购记录。")
    if unmatched:
        print(f"仍有 {len(unmatched)} 条未匹配，请检查 IP 或日期。")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
