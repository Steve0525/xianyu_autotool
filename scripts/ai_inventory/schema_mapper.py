from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

scripts_dir = str(Path(__file__).resolve().parents[1])
if scripts_dir not in sys.path:
    sys.path.insert(0, scripts_dir)

from feishu_common import all_pages

try:
    from .config import AI_TABLES, APP_TOKEN, OFFICIAL_TABLES
except ImportError:
    from ai_inventory.config import AI_TABLES, APP_TOKEN, OFFICIAL_TABLES


def field_name_to_id(table_id: str) -> dict[str, str]:
    fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/fields?page_size=100")
    return {field.get("field_name", ""): field.get("field_id", "") for field in fields if field.get("field_name")}


def read_schema_map(include_ai_tables: bool = True) -> dict[str, Any]:
    tables: dict[str, str] = {
        "official_purchase": OFFICIAL_TABLES.purchase,
        "official_sku": OFFICIAL_TABLES.sku,
        "official_inbound": OFFICIAL_TABLES.inbound,
    }
    if include_ai_tables:
        ai_tables = {
            "ai_task": AI_TABLES.task,
            "ai_inbound_draft": AI_TABLES.inbound_draft,
            "ai_sku_draft": AI_TABLES.sku_draft,
            "ai_exception": AI_TABLES.exception,
        }
        tables.update({key: table_id for key, table_id in ai_tables.items() if table_id})

    result: dict[str, Any] = {"app_token": APP_TOKEN, "tables": {}}
    for label, table_id in tables.items():
        try:
            result["tables"][label] = {"table_id": table_id, "fields": field_name_to_id(table_id)}
        except Exception as exc:
            result["tables"][label] = {"table_id": table_id, "error": str(exc)}
    return result


def main() -> None:
    print(json.dumps(read_schema_map(include_ai_tables=True), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
