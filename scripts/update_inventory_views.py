import json
import sys

from feishu_common import all_pages, request_json


APP_TOKEN = "JElebigu2atvS1sWqslc20oGnSe"
INBOUND = "tblVxO6jdNT9Q25Z"
OUTBOUND = "tblYdrsbDiXLrkhy"


def field_by_name(fields, name):
    return next((field for field in fields if field.get("field_name") == name), None)


def view_by_name(views, name):
    return next((view for view in views if view.get("view_name") == name), None)


def option_ids(field, names):
    options = (field.get("property") or {}).get("options") or []
    by_name = {option.get("name"): option.get("id") for option in options}
    missing = [name for name in names if name not in by_name]
    if missing:
        raise RuntimeError(f"Missing options for {field.get('field_name')}: {missing}")
    return [by_name[name] for name in names]


def update_view_filter(table_id, view_id, conditions, conjunction="and"):
    body = {"property": {"filter_info": {"conditions": conditions, "conjunction": conjunction}}}
    request_json("PATCH", f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/views/{view_id}", body=body)


def main():
    outbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/fields?page_size=100")
    inbound_fields = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/fields?page_size=100")
    outbound_views = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{OUTBOUND}/views?page_size=100")
    inbound_views = all_pages(f"/bitable/v1/apps/{APP_TOKEN}/tables/{INBOUND}/views?page_size=100")

    status = field_by_name(outbound_fields, "【填】库存处理状态")
    batch_alert = field_by_name(outbound_fields, "批次异常提示")
    inbound_alert = field_by_name(inbound_fields, "【查】库存异常提示")
    if not all([status, batch_alert, inbound_alert]):
        raise RuntimeError("Missing fields required for view filters")

    updates = []

    cancel_view = view_by_name(outbound_views, "取消/退款出库视图")
    if cancel_view:
        update_view_filter(
            OUTBOUND,
            cancel_view["view_id"],
            [
                {
                    "field_id": status["field_id"],
                    "operator": "is",
                    "value": json.dumps(option_ids(status, ["已取消不扣库", "已退款取消"]), ensure_ascii=False),
                }
            ],
        )
        updates.append("取消/退款出库视图")

    lock_view = view_by_name(outbound_views, "预占库存视图")
    if lock_view:
        update_view_filter(
            OUTBOUND,
            lock_view["view_id"],
            [
                {
                    "field_id": status["field_id"],
                    "operator": "is",
                    "value": json.dumps(option_ids(status, ["预占库存", "已分拣"]), ensure_ascii=False),
                }
            ],
        )
        updates.append("预占库存视图")

    outbound_exception = view_by_name(outbound_views, "库存异常视图")
    skipped = []

    if outbound_exception:
        try:
            update_view_filter(
                OUTBOUND,
                outbound_exception["view_id"],
                [{"field_id": batch_alert["field_id"], "operator": "isNot", "value": json.dumps(["正常"], ensure_ascii=False)}],
            )
            updates.append("出库-库存异常视图")
        except Exception as exc:
            skipped.append({"view": "出库-库存异常视图", "reason": str(exc)})

    inbound_exception = view_by_name(inbound_views, "库存异常视图")
    if inbound_exception:
        try:
            update_view_filter(
                INBOUND,
                inbound_exception["view_id"],
                [{"field_id": inbound_alert["field_id"], "operator": "is", "value": json.dumps(["库存异常"], ensure_ascii=False)}],
            )
            updates.append("入库-库存异常视图")
        except Exception as exc:
            skipped.append({"view": "入库-库存异常视图", "reason": str(exc)})

    print(json.dumps({"updated_views": updates, "skipped": skipped}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
