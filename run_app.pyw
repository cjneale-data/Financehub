"""Windowless launcher for the local app (started at log on by a Windows scheduled task; see README).

Runs `python -m finance app` and restarts it if it exits, logging to data/app.log.
"""
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG = ROOT / "data" / "app.log"
_WIN = sys.platform == "win32"
PYTHON = ROOT / ".venv" / ("Scripts/python.exe" if _WIN else "bin/python")
NO_WINDOW = 0x08000000 if _WIN else 0  # CREATE_NO_WINDOW


def main() -> None:
    LOG.parent.mkdir(exist_ok=True)
    while True:
        with open(LOG, "a", encoding="utf-8") as log:
            log.write(f"\n[{datetime.now():%Y-%m-%d %H:%M:%S}] starting app\n")
            log.flush()
            code = subprocess.call([str(PYTHON), "-m", "finance", "app"], cwd=ROOT,
                                   stdout=log, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
            log.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] app exited with code {code}; restarting in 10s\n")
        time.sleep(10)


if __name__ == "__main__":
    sys.exit(main())
