import json
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

from feishu_common import request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND_TABLE_ID = "tblVxO6jdNT9Q25Z"


def date_ms(year, month, day):
    tz = timezone(timedelta(hours=8))
    return int(datetime(year, month, day, tzinfo=tz).timestamp() * 1000)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 5:
        raise SystemExit(
            "Usage: python scripts/add_inventory_adjustment_record.py "
            "<标准商品名称> <数量> <实际单件成本> <备注>"
        )

    name = sys.argv[1]
    qty = float(sys.argv[2])
    unit_cost = float(sys.argv[3])
    note = sys.argv[4]
    today = datetime.now(timezone(timedelta(hours=8)))

    body = {
        "fields": {
            "标准商品名称": name,
            "入库数量": qty,
            "实际单件成本": unit_cost,
            "成本处理方式": "正常采购",
            "入库日期": date_ms(today.year, today.month, today.day),
            "批次备注": note,
        }
    }

    backup_dir = Path("data/feishu_backups/manual_inventory_adjustments")
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = today.strftime("%Y%m%d_%H%M%S")
    backup_path = backup_dir / f"pending_create_{stamp}.json"
    backup_path.write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")

    data = request_json(
        "POST",
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND_TABLE_ID}/records",
        body=body,
    )
    print(json.dumps({"created": data, "backup": str(backup_path)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
