#!/usr/bin/env bash
# Click-to-run launcher for Pop!_OS / Linux — Musubi H3 WebUI
# Always runs in the foreground of the terminal that launched it.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
URL="http://127.0.0.1:7865"
RUNS_DIR="$ROOT/data/runs"

if [[ -t 1 && -z "${DESKTOP_HOLD:-}" ]]; then
  trap 'echo; read -r -p "Press Enter to close… "' EXIT
fi

echo ""
printf '\033[36m'
cat << 'BANNER'
  __  __                 _     _
 |  \/  |_   _ ___ _   _| |__ (_ )
 | |\/| | | | / __| | | | '_ \| |
 | |  | | |_| \__ \ |_| | |_) | |
 |_|  |_|\__,_|___/\__,_|_.__/|_|
BANNER
printf '\033[0m'
printf '\033[90m  Musubi H3 Image LoRA WebUI — %s\033[0m\n' "$URL"
echo ""

if [[ -x "$ROOT/.venv/bin/uvicorn" ]]; then
  UVICORN="$ROOT/.venv/bin/uvicorn"
elif command -v uvicorn >/dev/null 2>&1; then
  UVICORN="uvicorn"
else
  echo "Install deps first:" >&2
  echo "  cd ~/musubi-webui && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
  exit 1
fi

if command -v curl >/dev/null 2>&1 && curl -sf -o /dev/null --max-time 1 "$URL/" 2>/dev/null; then
  echo "Already running at $URL"
  echo "Stop the other terminal / process first if you want a fresh start."
  if command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$URL" >/dev/null 2>&1 || true
  fi
  exit 1
fi

# Open the browser once the server responds (does not replace the server process).
(
  for _ in $(seq 1 60); do
    if curl -sf -o /dev/null --max-time 1 "$URL/" 2>/dev/null; then
      command -v xdg-open >/dev/null 2>&1 && xdg-open "$URL" >/dev/null 2>&1 || true
      exit 0
    fi
    sleep 0.5
  done
) &

export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"
# Keep third-party chatter down in this terminal; train progress comes from train.log.
export PYTHONWARNINGS="${PYTHONWARNINGS:-ignore}"
export UVICORN_LOG_LEVEL="${UVICORN_LOG_LEVEL:-warning}"

UV_PID=""
FOLLOW_PID=""
cleanup() {
  if [[ -n "${FOLLOW_PID:-}" ]]; then
    kill "$FOLLOW_PID" 2>/dev/null || true
    wait "$FOLLOW_PID" 2>/dev/null || true
    FOLLOW_PID=""
  fi
  if [[ -n "${UV_PID:-}" ]]; then
    # Kill the whole uvicorn/--reload process group.
    kill -TERM "-$UV_PID" 2>/dev/null || kill -TERM "$UV_PID" 2>/dev/null || true
    wait "$UV_PID" 2>/dev/null || true
    UV_PID=""
  fi
}
on_exit() {
  cleanup
  if [[ -t 1 && -z "${DESKTOP_HOLD:-}" ]]; then
    echo
    read -r -p "Press Enter to close… " || true
  fi
}
trap on_exit EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

latest_train_log() {
  # Prefer an actively growing train.log; fall back to newest mtime.
  find "$RUNS_DIR" -mindepth 2 -maxdepth 2 -type f \( -name 'train.log' -o -name 'preview.log' \) 2>/dev/null \
    | while read -r f; do
        # Skip install wizard logs
        case "$f" in
          */install/*) continue ;;
        esac
        printf '%s\t%s\n' "$(stat -c '%Y' "$f" 2>/dev/null || echo 0)" "$f"
      done \
    | sort -nr \
    | head -1 \
    | cut -f2-
}

follow_train_logs() {
  local current=""
  local tail_pid=""
  echo "Waiting for training / preview logs under data/runs/ …"
  echo "(uvicorn HTTP access logs are suppressed here)"
  echo ""
  while true; do
    local latest
    latest="$(latest_train_log || true)"
    if [[ -n "$latest" && -f "$latest" && "$latest" != "$current" ]]; then
      if [[ -n "$tail_pid" ]]; then
        kill "$tail_pid" 2>/dev/null || true
        wait "$tail_pid" 2>/dev/null || true
      fi
      current="$latest"
      printf '\n\033[90m── %s ──\033[0m\n' "${current#"$ROOT/"}"
      # Convert any leftover tqdm \r updates into readable lines.
      (
        # shellcheck disable=SC2002
        tail -n 30 -F "$current" 2>/dev/null | stdbuf -oL tr '\r' '\n'
      ) &
      tail_pid=$!
    fi
    sleep 1.5
  done
}

echo "Starting server in this terminal (Ctrl+C to stop)…"
echo "Training progress will stream below when a run writes train.log."
echo ""

# setsid so cleanup can signal the reload child tree.
setsid "$UVICORN" app.main:app \
  --host 127.0.0.1 \
  --port 7865 \
  --reload \
  --log-level warning \
  --no-access-log \
  &
UV_PID=$!

follow_train_logs &
FOLLOW_PID=$!

# Stay attached to uvicorn; follower dies via trap.
wait "$UV_PID"
