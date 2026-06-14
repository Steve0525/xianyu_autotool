from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path

from .database import get_product, init_db, list_skus, list_spec_groups
from .xianyu_automation import run_xianyu_publish_loop


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
TASK_PATH = DATA_DIR / "xianyu_task.json"
PID_PATH = DATA_DIR / "xianyu_worker.pid"


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python -m app.xianyu_worker <product_id>", file=sys.stderr)
        return 2

    init_db()
    product_id = int(sys.argv[1])
    product = get_product(product_id)
    if not product:
        print("商品不存在", file=sys.stderr)
        return 1

    product["skus"] = list_skus(product_id)
    product["spec_groups"] = list_spec_groups(product_id)
    write_pid()

    try:
        run_xianyu_publish_loop(product, load_next_product_task)
        return 0
    except Exception:
        traceback.print_exc()
        return 1
    finally:
        clear_pid()


def write_pid() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PID_PATH.write_text(str(os.getpid()), encoding="utf-8")


def clear_pid() -> None:
    try:
        if PID_PATH.exists() and PID_PATH.read_text(encoding="utf-8").strip() == str(os.getpid()):
            PID_PATH.unlink()
    except OSError:
        pass


def load_next_product_task() -> dict | None:
    if not TASK_PATH.exists():
        return None
    try:
        payload = json.loads(TASK_PATH.read_text(encoding="utf-8"))
        product_id = int(payload.get("product_id") or 0)
        created_at = float(payload.get("created_at") or 0)
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None
    if not product_id:
        return None

    try:
        TASK_PATH.unlink()
    except OSError:
        pass

    # Ignore stale handoff files from previous app sessions.
    if created_at and time.time() - created_at > 3600:
        return None

    init_db()
    product = get_product(product_id)
    if not product:
        print(f"queued product does not exist: {product_id}", flush=True)
        return None
    product["skus"] = list_skus(product_id)
    product["spec_groups"] = list_spec_groups(product_id)
    return product


if __name__ == "__main__":
    raise SystemExit(main())
