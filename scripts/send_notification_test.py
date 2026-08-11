from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime

ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.portfolio_monitor import CHINA_TZ, get_wecom_webhook, send_wecom_text  # noqa: E402
from src.watchlist_pullback_monitor import get_bark_endpoint, send_bark  # noqa: E402


def _now_text() -> str:
    return datetime.now(CHINA_TZ).isoformat(timespec="seconds")


def send_wecom() -> dict[str, object]:
    webhook = get_wecom_webhook()
    result: dict[str, object] = {"target": "wecom", "configured": bool(webhook)}
    if not webhook:
        result.update({"ok": False, "error": "WECOM_WEBHOOK not configured"})
        return result
    response = send_wecom_text(webhook, f"Codex WSL Enterprise WeChat connectivity test {_now_text()}")
    result.update({"ok": True, "response": response})
    return result


def send_bark_test() -> dict[str, object]:
    endpoint = get_bark_endpoint()
    result: dict[str, object] = {"target": "bark", "configured": bool(endpoint)}
    if not endpoint:
        result.update({"ok": False, "error": "BARK_DEVICE_KEY or BARK_URL not configured"})
        return result
    response = send_bark(
        endpoint,
        "Codex WSL Bark test",
        f"WSL Bark connectivity test {_now_text()}",
        group="stock-agent-test",
    )
    result.update({"ok": True, "response": response})
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Send sanitized WeCom/Bark connectivity test messages.")
    parser.add_argument("--target", choices=["wecom", "bark", "all"], default="all")
    args = parser.parse_args()

    senders = []
    if args.target in {"wecom", "all"}:
        senders.append(send_wecom)
    if args.target in {"bark", "all"}:
        senders.append(send_bark_test)

    ok = True
    for sender in senders:
        try:
            result = sender()
        except Exception as exc:  # noqa: BLE001 - CLI should report sanitized transport errors.
            result = {"target": sender.__name__, "configured": True, "ok": False, "error": f"{type(exc).__name__}: {exc}"}
        ok = ok and bool(result.get("ok"))
        print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
