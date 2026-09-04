from __future__ import annotations

import os
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

from .database import get_collection_batch, update_collection_batch


BASE_DIR = Path(__file__).resolve().parent.parent
LOG_DIR = BASE_DIR / "logs"


def launch_collection_worker(batch_id: int) -> None:
    if find_spec("playwright") is None:
        raise RuntimeError("当前 Python 环境没有安装 Playwright")
    batch = get_collection_batch(batch_id)
    if not batch:
        raise ValueError("采集批次不存在")
    if batch["status"] == "running":
        raise RuntimeError("该采集批次已经在运行")
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    log_path = LOG_DIR / f"xianyu_collection_{batch_id}.log"
    update_collection_batch(batch_id, status="running", error_message="")
    with log_path.open("a", encoding="utf-8") as log:
        try:
            subprocess.Popen(
                [sys.executable, "-m", "app.xianyu_collection_worker", str(batch_id)],
                cwd=str(BASE_DIR),
                env=env,
                stdout=log,
                stderr=log,
                stdin=subprocess.DEVNULL,
                creationflags=creationflags,
                close_fds=True,
            )
        except Exception:
            update_collection_batch(batch_id, status="failed", error_message="后台采集进程启动失败")
            raise
