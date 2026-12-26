#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

PID_FILE="$PROJECT_DIR/.doit-ai.pid"

if [[ ! -f "$PID_FILE" ]]; then
  echo "DOIT AI is not running (no .doit-ai.pid file found)."
  exit 0
fi

PID="$(cat "$PID_FILE" 2>/dev/null || true)"
if [[ -z "$PID" || ! "$PID" =~ ^[0-9]+$ ]]; then
  echo "Removing invalid PID file."
  rm -f "$PID_FILE"
  exit 0
fi

if ! kill -0 "$PID" 2>/dev/null; then
  echo "DOIT AI process (PID $PID) is not running. Cleaning up stale PID file."
  rm -f "$PID_FILE"
  exit 0
fi

CMD_LINE="$(ps -p "$PID" -o command= 2>/dev/null || true)"
if [[ "$CMD_LINE" != *"backend.app.main:app"* ]]; then
  echo "Refusing to stop PID $PID because it does not appear to be DOIT AI ($CMD_LINE)." >&2
  rm -f "$PID_FILE"
  exit 1
fi

kill -TERM "$PID"
for _ in $(seq 1 20); do
  if ! kill -0 "$PID" 2>/dev/null; then
    rm -f "$PID_FILE"
    echo "DOIT AI stopped (PID $PID)."
    exit 0
  fi
  sleep 0.5
done

echo "Force stopping DOIT AI (PID $PID)..."
kill -KILL "$PID" 2>/dev/null || true
rm -f "$PID_FILE"
echo "DOIT AI stopped (PID $PID)."
