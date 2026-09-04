from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path

from .account_profiles import account_profile_dir
from .database import (
    get_product,
    get_publish_job,
    get_xianyu_account,
    init_db,
    list_skus,
    list_spec_groups,
    update_publish_job,
)
from .services.publish_draft import build_publish_draft
from .xianyu_automation import run_xianyu_publish_loop


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
def worker_path(account_id: int, suffix: str) -> Path:
    return DATA_DIR / f"xianyu_worker_{int(account_id)}_{suffix}"


def main() -> int:
    if len(sys.argv) != 4:
        print("Usage: python -m app.xianyu_worker <product_id> <account_id> <publish_job_id>", file=sys.stderr)
        return 2

    init_db()
    product_id = int(sys.argv[1])
    account_id = int(sys.argv[2])
    publish_job_id = int(sys.argv[3])
    product = get_product(product_id)
    if not product:
        print("商品不存在", file=sys.stderr)
        return 1
    account = get_xianyu_account(account_id)
    if not account:
        print("目标账号不存在", file=sys.stderr)
        return 1

    product["skus"] = list_skus(product_id)
    product["spec_groups"] = list_spec_groups(product_id)
    product["publish_draft"] = build_publish_draft(product, product["skus"], product["spec_groups"], BASE_DIR)
    product["_target_account_id"] = account_id
    product["_publish_job_id"] = publish_job_id
    write_pid(account_id)

    try:
        update_publish_job(publish_job_id, "filling")
        run_xianyu_publish_loop(
            product,
            lambda: load_next_product_task(account_id),
            profile_dir=account_profile_dir(account),
            status_callback=lambda active_product, status, verification: update_publish_job(
                int(active_product.get("_publish_job_id") or publish_job_id),
                status,
                verification=verification,
                error="；".join(verification.get("errors") or []),
            ),
            completion_checker=lambda active_product: (
                (get_publish_job(int(active_product.get("_publish_job_id") or 0)) or {}).get("status")
                == "published"
            ),
        )
        return 0
    except Exception as exc:
        update_publish_job(publish_job_id, "failed", error=str(exc) or exc.__class__.__name__)
        traceback.print_exc()
        return 1
    finally:
        clear_pid(account_id)


def write_pid(account_id: int) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    worker_path(account_id, "pid").write_text(str(os.getpid()), encoding="utf-8")


def clear_pid(account_id: int) -> None:
    pid_path = worker_path(account_id, "pid")
    try:
        if pid_path.exists() and pid_path.read_text(encoding="utf-8").strip() == str(os.getpid()):
            pid_path.unlink()
    except OSError:
        pass
def load_next_product_task(account_id: int) -> dict | None:
    payload = pop_next_queued_task(account_id)
    if payload:
        return load_product_from_task(payload)

    task_path = worker_path(account_id, "task.json")
    if not task_path.exists():
        return None
    try:
        payload = json.loads(task_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None

    try:
        task_path.unlink()
    except OSError:
        pass

    return load_product_from_task(payload)


def pop_next_queued_task(account_id: int) -> dict | None:
    queue_path = worker_path(account_id, "queue.json")
    if not queue_path.exists():
        return None
    try:
        queue = json.loads(queue_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(queue, list) or not queue:
        return None

    payload = queue.pop(0)
    temp_path = queue_path.with_suffix(".tmp")
    try:
        if queue:
            temp_path.write_text(json.dumps(queue, ensure_ascii=False), encoding="utf-8")
            temp_path.replace(queue_path)
        else:
            queue_path.unlink()
    except OSError:
        pass
    return payload if isinstance(payload, dict) else None


def load_product_from_task(payload: dict) -> dict | None:
    try:
        product_id = int(payload.get("product_id") or 0)
        account_id = int(payload.get("account_id") or 0)
        publish_job_id = int(payload.get("publish_job_id") or 0)
        created_at = float(payload.get("created_at") or 0)
    except (ValueError, TypeError):
        return None
    if not product_id:
        return None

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
    product["publish_draft"] = build_publish_draft(product, product["skus"], product["spec_groups"], BASE_DIR)
    product["_target_account_id"] = account_id
    product["_publish_job_id"] = publish_job_id
    return product


if __name__ == "__main__":
    raise SystemExit(main())
