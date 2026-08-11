#!/usr/bin/env bash
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1

INTERVAL_SECONDS="${INTERVAL_SECONDS:-60}"
WATCHLIST_ID="${WATCHLIST_ID:-watchlist-2}"
NEAR_PCT="${NEAR_PCT:-1.5}"
COOLDOWN_MINUTES="${COOLDOWN_MINUTES:-15}"
PYTHON="${STOCK_AGENT_WSL_PYTHON:-$HOME/.venvs/stock-agent/bin/python}"
if [[ ! -x "$PYTHON" ]]; then
  PYTHON="$(command -v python3 || true)"
fi

LOG_DIR="$ROOT/data/wsl_monitors"
mkdir -p "$LOG_DIR"
BOOT_LOG="$LOG_DIR/start_wsl_monitors.log"

log() {
  printf '%s %s\n' "$(date --iso-8601=seconds)" "$*" >> "$BOOT_LOG"
}

process_matches() {
  local pid="$1"
  local script_path="$2"
  local cmdline
  cmdline="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)"
  local cwd
  cwd="$(readlink -f "/proc/$pid/cwd" 2>/dev/null || true)"
  [[ "$cwd" == "$ROOT" && "$cmdline" == *"$script_path"* ]]
}

stop_duplicates() {
  local name="$1"
  local script_path="$2"
  local keep_pid="${3:-}"

  local proc pid
  for proc in /proc/[0-9]*; do
    pid="${proc##*/}"
    if [[ -n "$keep_pid" && "$pid" == "$keep_pid" ]]; then
      continue
    fi
    if process_matches "$pid" "$script_path"; then
      kill "$pid" 2>/dev/null || true
      log "$name duplicate_stopped pid=$pid"
    fi
  done
}

if [[ -z "${PYTHON:-}" || ! -x "$PYTHON" ]]; then
  log "ERROR python_not_found"
  exit 1
fi

if ! "$PYTHON" - <<'PY' >> "$BOOT_LOG" 2>&1
import importlib
for name in ("pandas", "pyarrow", "requests"):
    importlib.import_module(name)
print("dependency_check=ok")
PY
then
  log "ERROR dependency_check_failed python=$PYTHON"
  exit 1
fi

start_if_needed() {
  local name="$1"
  local pid_file="$2"
  local stdout_log="$3"
  local stderr_log="$4"
  shift 4
  local script_path="$1"

  if [[ -s "$pid_file" ]]; then
    local pid
    pid="$(head -n 1 "$pid_file" 2>/dev/null || true)"
    if [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
      if process_matches "$pid" "$script_path"; then
        stop_duplicates "$name" "$script_path" "$pid"
        log "$name already_running pid=$pid"
        return 0
      fi
      local cmdline
      cmdline="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)"
      local cwd
      cwd="$(readlink -f "/proc/$pid/cwd" 2>/dev/null || true)"
      log "$name stale_pid_reused pid=$pid cwd=${cwd:-unknown} cmdline=$cmdline"
    else
      log "$name stale_pid_missing pid=${pid:-empty}"
    fi
    rm -f "$pid_file"
  fi

  stop_duplicates "$name" "$script_path"

  if command -v setsid >/dev/null 2>&1; then
    setsid -f "$PYTHON" "$@" >> "$stdout_log" 2>> "$stderr_log"
    local new_pid=""
    for _ in 1 2 3 4 5; do
      new_pid="$(pgrep -n -f "$script_path" || true)"
      if [[ -n "$new_pid" ]]; then
        break
      fi
      sleep 1
    done
    if [[ -z "$new_pid" ]]; then
      log "ERROR ${name}_start_failed script=$script_path"
      return 1
    fi
  else
    nohup "$PYTHON" "$@" >> "$stdout_log" 2>> "$stderr_log" &
    local new_pid="$!"
  fi
  printf '%s\n' "$new_pid" > "$pid_file"
  log "$name started pid=$new_pid command=$*"
}

start_if_needed \
  "portfolio" \
  "$LOG_DIR/portfolio_monitor_wsl.pid" \
  "$LOG_DIR/portfolio_monitor_wsl.out.log" \
  "$LOG_DIR/portfolio_monitor_wsl.err.log" \
  "scripts/portfolio_risk_monitor.py" \
  "monitor" \
  "--interval-seconds" \
  "$INTERVAL_SECONDS"

start_if_needed \
  "watchlist" \
  "$LOG_DIR/pullback_monitor_wsl.pid" \
  "$LOG_DIR/pullback_monitor_wsl.out.log" \
  "$LOG_DIR/pullback_monitor_wsl.err.log" \
  "scripts/watchlist_pullback_monitor.py" \
  "--watchlist-id" \
  "$WATCHLIST_ID" \
  "--near-pct" \
  "$NEAR_PCT" \
  "--cooldown-minutes" \
  "$COOLDOWN_MINUTES" \
  "monitor" \
  "--interval-seconds" \
  "$INTERVAL_SECONDS"
