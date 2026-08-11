from __future__ import annotations

import argparse
import ctypes
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "stock_analysis_app"
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
RUNNER = APP_DIR / "run_server_logged.py"
PID_PATH = APP_DIR / "server.pid"
STDOUT_LOG = APP_DIR / "server_stdout.log"
STDERR_LOG = APP_DIR / "server_error.log"
START_LOG = APP_DIR / "server_start.log"
APP_MARKER = "A股日K分析终端"


def _url(port: int, path: str = "/") -> str:
    return f"http://127.0.0.1:{port}{path}"


def _read_pid() -> int | None:
    try:
        text = PID_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _pid_exists(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if handle:
        kernel32.CloseHandle(handle)
        return True
    return False


def _kill_pid(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if _pid_exists(pid):
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
            if handle:
                try:
                    kernel32.TerminateProcess(handle, 1)
                finally:
                    kernel32.CloseHandle(handle)
    else:
        try:
            os.kill(pid, 15)
        except OSError:
            return


def _port_owners(port: int) -> list[int]:
    if os.name != "nt":
        return []
    completed = subprocess.run(
        ["netstat", "-ano"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="ignore",
        check=False,
    )
    owners: set[int] = set()
    for line in completed.stdout.splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0].upper() != "TCP":
            continue
        local_addr, state, pid_text = parts[1], parts[3].upper(), parts[-1]
        if state != "LISTENING":
            continue
        if local_addr.rsplit(":", 1)[-1] != str(port):
            continue
        try:
            owners.add(int(pid_text))
        except ValueError:
            continue
    return sorted(owners)


def _fetch(port: int, path: str = "/", timeout: float = 2.0) -> str | None:
    try:
        with urllib.request.urlopen(_url(port, path), timeout=timeout) as response:
            if response.status != 200:
                return None
            return response.read(200_000).decode("utf-8", errors="ignore")
    except (OSError, urllib.error.URLError):
        return None


def _http_ok(port: int) -> bool:
    return _fetch(port, "/", timeout=2.0) is not None


def _looks_like_stock_app(port: int) -> bool:
    content = _fetch(port, "/", timeout=2.0)
    return bool(content and (APP_MARKER in content or "A-Share" in content))


def _tail(path: Path, lines: int = 30) -> str:
    if not path.exists():
        return ""
    try:
        rows = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(rows[-lines:])


def _stop_pidfile() -> None:
    pid = _read_pid()
    if pid is None:
        return
    if _pid_exists(pid):
        print(f"Stopping stock app pid={pid}")
        _kill_pid(pid)
        for _ in range(20):
            if not _pid_exists(pid):
                break
            time.sleep(0.25)
    try:
        PID_PATH.unlink()
    except OSError:
        pass


def _stop_port_owners(port: int, replace_port_owner: bool) -> None:
    owners = _port_owners(port)
    if not owners:
        return
    if not replace_port_owner:
        print(f"Port {port} is still occupied by pid(s): {', '.join(map(str, owners))}")
        return
    if not _looks_like_stock_app(port):
        raise SystemExit(f"Port {port} is occupied, but it does not look like this stock app. Refusing to kill it.")
    for pid in owners:
        if pid > 0 and _pid_exists(pid):
            print(f"Stopping old stock app port owner pid={pid}")
            _kill_pid(pid)
    for _ in range(20):
        if not _port_owners(port):
            break
        time.sleep(0.25)


def stop(args: argparse.Namespace) -> int:
    _stop_pidfile()
    _stop_port_owners(args.port, args.replace_port_owner)
    if _http_ok(args.port):
        print(f"Still reachable: {_url(args.port)}")
        return 1
    print("Stock app stopped")
    return 0


def start(args: argparse.Namespace) -> int:
    if not PYTHON.exists():
        print(f"Missing virtualenv Python: {PYTHON}", file=sys.stderr)
        return 1
    if _http_ok(args.port):
        print(f"Stock app already running: {_url(args.port)}")
        return 0

    owners = _port_owners(args.port)
    if owners:
        if args.replace_port_owner:
            _stop_port_owners(args.port, replace_port_owner=True)
        else:
            print(f"Port {args.port} is occupied by pid(s): {', '.join(map(str, owners))}", file=sys.stderr)
            return 1

    STDOUT_LOG.parent.mkdir(parents=True, exist_ok=True)
    out = STDOUT_LOG.open("a", encoding="utf-8")
    err = STDERR_LOG.open("a", encoding="utf-8")
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    subprocess.Popen(
        [str(PYTHON), str(RUNNER), str(args.port)],
        cwd=str(APP_DIR),
        stdout=out,
        stderr=err,
        stdin=subprocess.DEVNULL,
        creationflags=flags,
        env=env,
    )

    deadline = time.time() + args.timeout
    while time.time() < deadline:
        if _http_ok(args.port):
            pid = _read_pid()
            suffix = f" pid={pid}" if pid else ""
            print(f"Stock app running: {_url(args.port)}{suffix}")
            if args.open:
                _open_browser(_url(args.port))
            return 0
        time.sleep(0.5)

    print(f"Stock app failed to become healthy within {args.timeout:.0f}s", file=sys.stderr)
    print("\nserver_start.log:")
    print(_tail(START_LOG) or "(empty)")
    print("\nserver_error.log:")
    print(_tail(STDERR_LOG) or "(empty)")
    return 1


def restart(args: argparse.Namespace) -> int:
    _stop_pidfile()
    _stop_port_owners(args.port, args.replace_port_owner)
    return start(args)


def status(args: argparse.Namespace) -> int:
    pid = _read_pid()
    owners = _port_owners(args.port)
    print(f"URL: {_url(args.port)}")
    print(f"PID file: {pid if pid else 'missing'}")
    print(f"Port owners: {', '.join(map(str, owners)) if owners else 'none'}")
    print(f"HTTP: {'ok' if _http_ok(args.port) else 'down'}")
    meta = _fetch(args.port, "/api/meta/status", timeout=3.0)
    if meta:
        print(f"Meta: {meta}")
    return 0


def health(args: argparse.Namespace) -> int:
    meta = _fetch(args.port, "/api/meta/status", timeout=3.0)
    if meta:
        if not args.quiet:
            print(f"Stock app healthy: {_url(args.port)}")
            print(f"Meta: {meta}")
        return 0
    if not args.quiet:
        print(f"Stock app down: {_url(args.port)}")
    return 1


def _open_browser(url: str) -> None:
    if os.name == "nt":
        os.startfile(url)  # type: ignore[attr-defined]
        return
    subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage the local stock analysis web app.")
    parser.add_argument("action", choices=["start", "stop", "restart", "status", "health"])
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--timeout", type=float, default=25)
    parser.add_argument("--open", action="store_true", help="Open the app in the default browser after start.")
    parser.add_argument("--quiet", action="store_true", help="Only use the process exit code for health checks.")
    parser.add_argument(
        "--replace-port-owner",
        action="store_true",
        help="When the port is already used by this stock app, stop the old owner and continue.",
    )
    args = parser.parse_args()

    if args.action == "start":
        return start(args)
    if args.action == "stop":
        return stop(args)
    if args.action == "restart":
        return restart(args)
    if args.action == "health":
        return health(args)
    return status(args)


if __name__ == "__main__":
    raise SystemExit(main())
