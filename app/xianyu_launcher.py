from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from importlib.util import find_spec
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent
LOG_DIR = BASE_DIR / "logs"
LOG_PATH = LOG_DIR / "xianyu_worker.log"
DATA_DIR = BASE_DIR / "data"
TASK_PATH = DATA_DIR / "xianyu_task.json"
TASK_QUEUE_PATH = DATA_DIR / "xianyu_task_queue.json"
PID_PATH = DATA_DIR / "xianyu_worker.pid"
WORKER_ACCOUNT_PATH = DATA_DIR / "xianyu_worker_account.txt"
WORKER_CODE_PATHS = [
    BASE_DIR / "app" / "xianyu_automation.py",
    BASE_DIR / "app" / "xianyu_worker.py",
    BASE_DIR / "app" / "xianyu_launcher.py",
]


def launch_xianyu_worker(product_id: int, account_id: int, publish_job_id: int) -> str:
    if find_spec("playwright") is None:
        raise RuntimeError(
            "The current Python environment does not have playwright installed. Run: python -m pip install -r requirements.txt"
        )

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    if is_worker_running(account_id):
        queue_length = write_task(product_id, account_id, publish_job_id)
        with LOG_PATH.open("a", encoding="utf-8") as log:
            log.write(f"\n--- queued product {product_id} for existing worker; queue={queue_length} ---\n")
        return "queued"

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"

    creationflags = 0
    if os.name == "nt":
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP

    with LOG_PATH.open("a", encoding="utf-8") as log:
        log.write(f"\n--- start product {product_id} ---\n")
        subprocess.Popen(
            [
                sys.executable,
                "-m",
                "app.xianyu_worker",
                str(product_id),
                str(account_id),
                str(publish_job_id),
            ],
            cwd=str(BASE_DIR),
            env=env,
            stdout=log,
            stderr=log,
            stdin=subprocess.DEVNULL,
            creationflags=creationflags,
            close_fds=True,
        )
    return "started"


def worker_path(account_id: int, suffix: str) -> Path:
    return DATA_DIR / f"xianyu_worker_{int(account_id)}_{suffix}"


def write_task(product_id: int, account_id: int, publish_job_id: int) -> int:
    queue = read_task_queue(account_id)
    queue.append(
        {
            "product_id": product_id,
            "account_id": account_id,
            "publish_job_id": publish_job_id,
            "created_at": time.time(),
        }
    )
    queue_path = worker_path(account_id, "queue.json")
    temp_path = queue_path.with_suffix(".tmp")
    temp_path.write_text(
        json.dumps(queue, ensure_ascii=False),
        encoding="utf-8",
    )
    temp_path.replace(queue_path)
    return len(queue)


def read_task_queue(account_id: int) -> list[dict]:
    try:
        payload = json.loads(worker_path(account_id, "queue.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        payload = []
    if not isinstance(payload, list):
        return []
    return [item for item in payload if isinstance(item, dict)]


def is_worker_running(account_id: int) -> bool:
    pid_path = worker_path(account_id, "pid")
    try:
        pid = int(pid_path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        if worker_started_before_code_update(pid, account_id):
            terminate_worker(pid, account_id)
            return False
        return True
    except OSError:
        try:
            pid_path.unlink()
        except OSError:
            pass
        return False


def worker_started_before_code_update(pid: int, account_id: int) -> bool:
    pid_path = worker_path(account_id, "pid")
    try:
        worker_started_at = pid_path.stat().st_mtime
    except OSError:
        return False
    for path in WORKER_CODE_PATHS:
        try:
            if path.stat().st_mtime > worker_started_at:
                with LOG_PATH.open("a", encoding="utf-8") as log:
                    log.write(f"\n--- restart worker because code changed: {path.name} ---\n")
                return True
        except OSError:
            continue
    return False


def terminate_worker(pid: int, account_id: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            break
        time.sleep(0.25)
    try:
        worker_path(account_id, "pid").unlink()
    except OSError:
        pass
    # Chromium can keep its profile lock briefly after the worker exits.
    time.sleep(2)
