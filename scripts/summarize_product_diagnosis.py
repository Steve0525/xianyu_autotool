import json
import sys
from collections import defaultdict
from pathlib import Path


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2:
        raise SystemExit("Usage: python scripts/summarize_product_diagnosis.py <diagnosis-json>")
    path = Path(sys.argv[1])
    data = json.loads(path.read_text(encoding="utf-8"))
    target = data["target_summary"]
    inbound = target.get("inbound") or []
    outbound = target.get("outbound") or []

    print("Inbound totals")
    print(
        "入库",
        sum(row["入库数量"] for row in inbound),
        "已出库",
        sum(row["已出库数量"] for row in inbound),
        "已锁定",
        sum(row["已锁定数量"] for row in inbound),
        "可售",
        sum(row["可售剩余数量"] for row in inbound),
    )
    print("Outbound totals")
    print(
        "出库记录数",
        len(outbound),
        "出库数量",
        sum(row["出库数量"] for row in outbound),
        "锁定",
        sum(row["锁定数量"] for row in outbound),
        "有效扣减",
        sum(row["有效扣减数量"] for row in outbound),
    )

    groups = defaultdict(lambda: {"count": 0, "qty": 0.0, "lock": 0.0, "deduct": 0.0})
    for row in outbound:
        key = (row["订单状态"], row["库存异常状态"])
        groups[key]["count"] += 1
        groups[key]["qty"] += row["出库数量"]
        groups[key]["lock"] += row["锁定数量"]
        groups[key]["deduct"] += row["有效扣减数量"]

    print("\nGroups")
    for (order_status, manual_status), value in sorted(groups.items()):
        print(
            f"{order_status or '<空>'} / {manual_status or '<空>'}:",
            f"count={value['count']}",
            f"qty={value['qty']}",
            f"lock={value['lock']}",
            f"deduct={value['deduct']}",
        )

    print("\nLocked or pending rows")
    for row in outbound:
        if row["锁定数量"] or row["订单状态"] in ("已分拣", "收到订单"):
            print(
                row["订单明细编号"],
                "订单状态=" + row["订单状态"],
                "手动状态=" + (row["库存异常状态"] or "<空>"),
                "锁定=" + str(row["锁定数量"]),
                "扣减=" + str(row["有效扣减数量"]),
                "批次=" + ",".join(row["出库批次"]),
            )

    print("\nOdd rows")
    for row in outbound:
        if row["订单状态"] == "已发货" and row["库存异常状态"] != "已发货扣库":
            print(
                "已发货但手动状态不是已发货扣库:",
                row["订单明细编号"],
                row["库存异常状态"] or "<空>",
                "锁定",
                row["锁定数量"],
                "扣减",
                row["有效扣减数量"],
            )
        if row["订单状态"] in ("已取消", "已退款", "退款关闭", "交易关闭") and (
            row["锁定数量"] or row["有效扣减数量"]
        ):
            print(
                "取消/退款但仍锁定或扣减:",
                row["订单明细编号"],
                row["订单状态"],
                row["库存异常状态"] or "<空>",
                "锁定",
                row["锁定数量"],
                "扣减",
                row["有效扣减数量"],
            )


if __name__ == "__main__":
    main()
