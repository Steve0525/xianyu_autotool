import json
import sys
from datetime import datetime
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUT_DIR = Path("data/feishu_backups/remove_standard_sku_migration_fields")

TABLES = {
    "入库": "tblVxO6jdNT9Q25Z",
    "出库": "tblYdrsbDiXLrkhy",
    "SKU": "tblEuHjWUyEMAlmP",
}

FIELDS_TO_REMOVE = {
    "入库": ["标准SKU（数据清洗用）"],
    "出库": ["批次标准SKU", "出库标准SKU_ID", "批次标准SKU_ID", "批次SKU一致性"],
    "SKU": ["【算】累积入库数量（标准SKU）"],
}


def field_by_name(fields, name):
    return next((field for field in fields if field.get("field_name") == name), None)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    all_fields = {}
    all_records = {}
    targets = []
    for table_name, table_id in TABLES.items():
        fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields?page_size=100")
        records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/records?page_size=500")
        all_fields[table_name] = fields
        all_records[table_name] = records
        for field_name in FIELDS_TO_REMOVE.get(table_name, []):
            field = field_by_name(fields, field_name)
            if field:
                targets.append(
                    {
                        "table_name": table_name,
                        "table_id": table_id,
                        "field_id": field["field_id"],
                        "field_name": field_name,
                    }
                )

    target_field_ids = {target["field_id"] for target in targets}
    references = []
    for table_name, fields in all_fields.items():
        for field in fields:
            if field.get("field_id") in target_field_ids:
                continue
            blob = json.dumps(field, ensure_ascii=False)
            for field_id in target_field_ids:
                if field_id in blob:
                    references.append(
                        {
                            "table_name": table_name,
                            "field_id": field.get("field_id"),
                            "field_name": field.get("field_name"),
                            "references_removed_field_id": field_id,
                            "property": field.get("property"),
                        }
                    )
    if references:
        raise RuntimeError("Refusing to delete: remaining field references exist: " + json.dumps(references, ensure_ascii=False))

    backup = {
        "targets": targets,
        "fields": all_fields,
        "record_values": {},
    }
    for target in targets:
        values = []
        for record in all_records[target["table_name"]]:
            fields = record.get("fields") or {}
            if target["field_name"] in fields:
                values.append(
                    {
                        "record_id": record["record_id"],
                        target["field_name"]: fields.get(target["field_name"]),
                    }
                )
        backup["record_values"][f"{target['table_name']}.{target['field_name']}"] = values

    backup_path = OUT_DIR / f"backup_before_remove_{stamp}.json"
    backup_path.write_text(json.dumps(backup, ensure_ascii=False, indent=2), encoding="utf-8")

    deleted = []
    for target in targets:
        request_json(
            "DELETE",
            f"/bitable/v1/apps/{APP_TOKEN}/tables/{target['table_id']}/fields/{target['field_id']}",
        )
        deleted.append(target)

    # Verify by name and by field id.
    remaining = []
    for table_name, table_id in TABLES.items():
        fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields?page_size=100")
        for field in fields:
            if field.get("field_name") in FIELDS_TO_REMOVE.get(table_name, []) or field.get("field_id") in target_field_ids:
                remaining.append(
                    {
                        "table_name": table_name,
                        "field_id": field.get("field_id"),
                        "field_name": field.get("field_name"),
                    }
                )

    result = {
        "backup": str(backup_path),
        "deleted": deleted,
        "remaining": remaining,
    }
    result_path = OUT_DIR / f"result_{stamp}.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
