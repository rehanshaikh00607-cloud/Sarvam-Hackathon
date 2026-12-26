#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

PID_FILE="$PROJECT_DIR/.doit-ai.pid"
LOG_FILE="$PROJECT_DIR/doit-ai.log"
PYTHON_BIN="$PROJECT_DIR/.venv/bin/python"
UVICORN_BIN="$PROJECT_DIR/.venv/bin/uvicorn"
HOST="127.0.0.1"
PORT="8000"
URL="http://${HOST}:${PORT}"

if [[ ! -x "$PYTHON_BIN" || ! -x "$UVICORN_BIN" ]]; then
  echo "Error: Python virtual environment not found at $PROJECT_DIR/.venv." >&2
  echo "Run: python -m venv .venv && .venv/bin/pip install -r backend/requirements.txt" >&2
  exit 1
fi

if ! "$PYTHON_BIN" -c "import fastapi, uvicorn, httpx, sarvamai, pydantic" >/dev/null 2>&1; then
  echo "Error: Missing required backend Python dependencies in .venv." >&2
  echo "Run: .venv/bin/pip install -r backend/requirements.txt" >&2
  exit 1
fi

if [[ ! -f "$PROJECT_DIR/frontend/dist/index.html" ]]; then
  echo "frontend/dist not found; building production frontend..."
  npm --prefix "$PROJECT_DIR/frontend" run build
fi

if [[ -f "$PID_FILE" ]]; then
  EXISTING_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [[ -n "$EXISTING_PID" && "$EXISTING_PID" =~ ^[0-9]+$ ]] && kill -0 "$EXISTING_PID" 2>/dev/null; then
    CMD_LINE="$(ps -p "$EXISTING_PID" -o command= 2>/dev/null || true)"
    if [[ "$CMD_LINE" == *"backend.app.main:app"* ]]; then
      echo "DOIT AI is already running (PID $EXISTING_PID) at $URL"
      echo "Logs: $LOG_FILE"
      exit 0
    fi
  fi
  rm -f "$PID_FILE"
fi

if "$PYTHON_BIN" -c "import socket, sys; s = socket.socket(); s.settimeout(0.5); err = s.connect_ex(('127.0.0.1', 8000)); s.close(); sys.exit(0 if err == 0 else 1)" 2>/dev/null; then
  if "$PYTHON_BIN" -c "import json, urllib.request, sys; data = json.loads(urllib.request.urlopen('$URL/health', timeout=2).read()); sys.exit(0 if data.get('app') == 'DOIT AI' else 1)" 2>/dev/null; then
    echo "DOIT AI is already responding at $URL (started outside start.sh)."
    exit 0
  fi
  echo "Error: Port $PORT is already occupied by another process." >&2
  lsof -nP -iTCP:"$PORT" -sTCP:LISTEN 2>/dev/null || true
  echo "Stop the process using port $PORT and try ./start.sh again." >&2
  exit 1
fi

nohup "$UVICORN_BIN" backend.app.main:app --host "$HOST" --port "$PORT" --workers 1 >> "$LOG_FILE" 2>&1 < /dev/null &
SERVER_PID=$!
echo "$SERVER_PID" > "$PID_FILE"

for _ in $(seq 1 30); do
  if ! kill -0 "$SERVER_PID" 2>/dev/null; then
    echo "Error: DOIT AI exited unexpectedly during startup. Recent logs:" >&2
    tail -n 30 "$LOG_FILE" >&2 || true
    rm -f "$PID_FILE"
    exit 1
  fi
  if "$PYTHON_BIN" -c "import json, urllib.request, sys; r = urllib.request.urlopen('$URL/health', timeout=1); data = json.loads(r.read()); sys.exit(0 if r.status == 200 and data.get('status') == 'ok' else 1)" 2>/dev/null; then
    echo "DOIT AI started (PID $SERVER_PID) at $URL"
    echo "Logs: $LOG_FILE"
    exit 0
  fi
  sleep 0.5
done

echo "Error: Timed out waiting for $URL/health. Recent logs:" >&2
tail -n 30 "$LOG_FILE" >&2 || true
kill -TERM "$SERVER_PID" 2>/dev/null || true
rm -f "$PID_FILE"
exit 1
