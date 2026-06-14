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
PID_PATH = DATA_DIR / "xianyu_worker.pid"
WORKER_CODE_PATHS = [
    BASE_DIR / "app" / "xianyu_automation.py",
    BASE_DIR / "app" / "xianyu_worker.py",
    BASE_DIR / "app" / "xianyu_launcher.py",
]


def launch_xianyu_worker(product_id: int) -> None:
    if find_spec("playwright") is None:
        raise RuntimeError(
            "The current Python environment does not have playwright installed. Run: python -m pip install -r requirements.txt"
        )

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    if is_worker_running():
        write_task(product_id)
        with LOG_PATH.open("a", encoding="utf-8") as log:
            log.write(f"\n--- queued product {product_id} for existing worker ---\n")
        return

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"

    creationflags = 0
    if os.name == "nt":
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP

    with LOG_PATH.open("a", encoding="utf-8") as log:
        log.write(f"\n--- start product {product_id} ---\n")
        subprocess.Popen(
            [sys.executable, "-m", "app.xianyu_worker", str(product_id)],
            cwd=str(BASE_DIR),
            env=env,
            stdout=log,
            stderr=log,
            stdin=subprocess.DEVNULL,
            creationflags=creationflags,
            close_fds=True,
        )


def write_task(product_id: int) -> None:
    temp_path = TASK_PATH.with_suffix(".tmp")
    temp_path.write_text(
        json.dumps({"product_id": product_id, "created_at": time.time()}, ensure_ascii=False),
        encoding="utf-8",
    )
    temp_path.replace(TASK_PATH)


def is_worker_running() -> bool:
    try:
        pid = int(PID_PATH.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        if worker_started_before_code_update(pid):
            terminate_worker(pid)
            return False
        return True
    except OSError:
        try:
            PID_PATH.unlink()
        except OSError:
            pass
        return False


def worker_started_before_code_update(pid: int) -> bool:
    try:
        worker_started_at = PID_PATH.stat().st_mtime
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


def terminate_worker(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass
    try:
        PID_PATH.unlink()
    except OSError:
        pass
    time.sleep(1)
