from __future__ import annotations

import sys
import traceback
import os
from datetime import datetime
from pathlib import Path


APP_DIR = Path(__file__).resolve().parent
LOG_PATH = APP_DIR / "server_start.log"
PID_PATH = APP_DIR / "server.pid"


def log(message: str) -> None:
    LOG_PATH.open("a", encoding="utf-8").write(f"{datetime.now().isoformat(timespec='seconds')} {message}\n")


def main() -> None:
    try:
        host = os.environ.get("STOCK_APP_HOST", "127.0.0.1")
        LOG_PATH.write_text("", encoding="utf-8")
        log(f"argv={sys.argv!r}")
        log(f"pid={os.getpid()}")
        log("importing app")
        import app

        port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
        log(f"binding {host}:{port}")
        PID_PATH.write_text(str(os.getpid()), encoding="utf-8")
        server = app.AppServer((host, port), app.Handler)
        log(f"listening {server.server_address!r}")
        server.serve_forever()
    except Exception:
        log("exception")
        log(traceback.format_exc())
        raise


if __name__ == "__main__":
    main()
