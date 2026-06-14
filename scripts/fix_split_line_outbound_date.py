import json
from pathlib import Path

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
OUTBOUND = "tblYdrsbDiXLrkhy"
SOURCE_LINE = "O-02970"
SPLIT_LINE = "O-09063"
OUT_DIR = Path("data/feishu_backups/profit_reconciliation/date_fixes")


def text_value(value):
    if value is None:
        return ""
    if isinstance(value, list):
        return " ".join(text_value(item) for item in value).strip()
    if isinstance(value, dict):
        for key in ("text", "name", "value", "number"):
            if key in value:
                return text_value(value[key])
        return json.dumps(value, ensure_ascii=False)
    return str(value).strip()


def main():
    records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records?page_size=500")
    by_line = {text_value((record.get("fields") or {}).get("订单明细编号")): record for record in records}
    source = by_line.get(SOURCE_LINE)
    split = by_line.get(SPLIT_LINE)
    if not source or not split:
        raise RuntimeError(f"Missing source/split line: {SOURCE_LINE}, {SPLIT_LINE}")
    source_date = (source.get("fields") or {}).get("出库日期")
    split_fields = split.get("fields") or {}
    backup = {
        "source_line": SOURCE_LINE,
        "source_record_id": source["record_id"],
        "source_date": source_date,
        "split_line": SPLIT_LINE,
        "split_record_id": split["record_id"],
        "old_split_date": split_fields.get("出库日期"),
        "old_split_fields": {
            "订单表": split_fields.get("订单表"),
            "商品名称": split_fields.get("商品名称") or split_fields.get("商品名称（手动）"),
            "出库数量": split_fields.get("出库数量"),
            "出库批次": split_fields.get("出库批次"),
        },
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    backup_path = OUT_DIR / f"{SPLIT_LINE}_date_fix_backup.json"
    backup_path.write_text(json.dumps(backup, ensure_ascii=False, indent=2), encoding="utf-8")
    request_json(
        "POST",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/records/batch_update",
        body={"records": [{"record_id": split["record_id"], "fields": {"出库日期": source_date}}]},
    )
    result = {**backup, "new_split_date": source_date, "backup": str(backup_path)}
    result_path = OUT_DIR / f"{SPLIT_LINE}_date_fix_result.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
