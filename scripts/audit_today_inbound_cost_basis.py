import csv
import json
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

from feishu_common import all_pages


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND_TABLE_ID = "tblVxO6jdNT9Q25Z"
SKU_TABLE_ID = "tblEuHjWUyEMAlmP"
OUT_DIR = Path("data/feishu_backups/inventory_price_audit")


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


def number_value(value):
    if value in (None, ""):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, list):
        return sum(number_value(item) for item in value)
    if isinstance(value, dict):
        for key in ("value", "number", "text"):
            if key in value:
                return number_value(value[key])
    try:
        return float(str(value).replace(",", "").strip())
    except ValueError:
        return 0.0


def date_str(value):
    if value in (None, ""):
        return ""
    if isinstance(value, list):
        return date_str(value[0]) if value else ""
    if isinstance(value, dict):
        return date_str(value.get("value") or value.get("text"))
    try:
        raw = int(float(value))
        # Feishu date fields are epoch milliseconds.
        if raw > 10_000_000_000:
            tz = timezone(timedelta(hours=8))
            return datetime.fromtimestamp(raw / 1000, tz=tz).strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return text


def write_csv(path, rows):
    fieldnames = [
        "record_id",
        "入库ID",
        "入库日期",
        "标准商品名称",
        "入库数量",
        "实际单件成本",
        "表内进货总价",
        "商家售价",
        "实际成本口径",
        "商家售价口径",
        "成本处理方式",
        "批次备注",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    target_date = sys.argv[1] if len(sys.argv) > 1 else datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")

    inbound_records = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND_TABLE_ID}/records?page_size=500")
    sku_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{SKU_TABLE_ID}/fields?page_size=100")
    inbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND_TABLE_ID}/fields?page_size=100")

    rows = []
    for record in inbound_records:
        fields = record.get("fields") or {}
        inbound_date = date_str(fields.get("入库日期"))
        if inbound_date != target_date:
            continue
        qty = number_value(fields.get("入库数量"))
        actual_cost = number_value(fields.get("实际单件成本"))
        merchant_price = number_value(fields.get("商家售价"))
        purchase_total = number_value(fields.get("进货总价"))
        rows.append(
            {
                "record_id": record["record_id"],
                "入库ID": text_value(fields.get("入库ID")),
                "入库日期": inbound_date,
                "标准商品名称": text_value(fields.get("标准商品名称")),
                "入库数量": qty,
                "实际单件成本": actual_cost,
                "表内进货总价": purchase_total,
                "商家售价": merchant_price,
                "实际成本口径": qty * actual_cost,
                "商家售价口径": qty * merchant_price,
                "成本处理方式": text_value(fields.get("成本处理方式")),
                "批次备注": text_value(fields.get("批次备注")),
            }
        )

    totals = {
        "target_date": target_date,
        "inbound_rows": len(rows),
        "入库数量合计": round(sum(row["入库数量"] for row in rows), 2),
        "实际成本口径合计": round(sum(row["实际成本口径"] for row in rows), 2),
        "表内进货总价合计": round(sum(row["表内进货总价"] for row in rows), 2),
        "商家售价口径合计": round(sum(row["商家售价口径"] for row in rows), 2),
        "商家售价口径减实际成本": round(sum(row["商家售价口径"] - row["实际成本口径"] for row in rows), 2),
        "表内进货总价减实际成本": round(sum(row["表内进货总价"] - row["实际成本口径"] for row in rows), 2),
    }

    formula_fields = []
    for field in sku_fields + inbound_fields:
        name = field.get("field_name", "")
        prop = field.get("property") or {}
        formula = prop.get("formula_expression") or prop.get("formula") or ""
        if any(key in name for key in ("库存总价", "库存总价值", "库存进货", "进货总价", "可售库存成本")) or any(
            key in formula for key in ("fldbgSZb90", "fldmadhtQn", "fldxGdIylU", "flduvghjXq", "fldXuMxtZP")
        ):
            formula_fields.append(
                {
                    "field_name": name,
                    "field_id": field.get("field_id"),
                    "table": "SKU" if field in sku_fields else "入库",
                    "type": field.get("type"),
                    "formula": formula,
                }
            )

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    detail_path = OUT_DIR / f"today_inbound_cost_basis_{target_date}_{stamp}.csv"
    summary_path = OUT_DIR / f"today_inbound_cost_basis_{target_date}_{stamp}.json"
    write_csv(detail_path, rows)
    result = {
        "totals": totals,
        "top_rows_by_diff": sorted(rows, key=lambda row: abs(row["商家售价口径"] - row["实际成本口径"]), reverse=True)[:30],
        "formula_fields": formula_fields,
        "files": {
            "detail": str(detail_path),
            "summary": str(summary_path),
        },
    }
    summary_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
