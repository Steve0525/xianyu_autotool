import json

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OLD_PRODUCT_NAME_FIELDS = {
    "商品名称",
    "商品名称（扫码）",
    "商品名称（手动）",
    "商品名称_",
    "原始商品名称",
}


def main():
    tables = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables?page_size=100")
    table_names = {}
    table_fields = {}
    all_fields = {}

    for table in tables:
        table_id = table["table_id"]
        table_name = table.get("name") or table.get("table_name") or table_id
        table_names[table_id] = table_name
        fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields?page_size=100")
        table_fields[table_id] = fields
        for field in fields:
            all_fields[field["field_id"]] = {
                "table": table_name,
                "table_id": table_id,
                "name": field.get("field_name", ""),
            }

    old_name_ids = {
        field_id: meta
        for field_id, meta in all_fields.items()
        if meta["name"] in OLD_PRODUCT_NAME_FIELDS
    }
    standard_ids = {
        field_id: meta
        for field_id, meta in all_fields.items()
        if meta["name"] == "标准商品名称"
    }

    report = []
    for table_id, fields in table_fields.items():
        hits = []
        for field in fields:
            field_name = field.get("field_name", "")
            prop_text = json.dumps(field.get("property") or {}, ensure_ascii=False)
            reasons = []
            if field["field_id"] in old_name_ids:
                reasons.append("字段本身是商品名称相关字段")

            refs = []
            for ref_id, meta in old_name_ids.items():
                if ref_id in prop_text:
                    refs.append(f"{meta['table']}.{meta['name']}")
            if refs:
                reasons.append("引用/查找旧商品名称字段: " + ", ".join(sorted(set(refs))))
            elif "商品名称" in prop_text:
                reasons.append("属性文本包含“商品名称”")

            if reasons:
                hits.append(
                    {
                        "field": field_name,
                        "type": field.get("type"),
                        "reason": "；".join(reasons),
                    }
                )
        if hits:
            report.append({"table": table_names[table_id], "table_id": table_id, "hits": hits})

    print(json.dumps({"references": report, "old_name_ids": old_name_ids, "standard_ids": standard_ids}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
