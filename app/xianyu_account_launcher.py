from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent
LOG_DIR = BASE_DIR / "logs"


def launch_account_browser(account_id: int) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    with (LOG_DIR / f"xianyu_account_{account_id}.log").open("a", encoding="utf-8") as log:
        subprocess.Popen(
            [sys.executable, "-m", "app.xianyu_account_worker", str(account_id)],
            cwd=str(BASE_DIR),
            env=env,
            stdout=log,
            stderr=log,
            stdin=subprocess.DEVNULL,
            creationflags=creationflags,
            close_fds=True,
        )
