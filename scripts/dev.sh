#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
API_HOST="${API_HOST:-127.0.0.1}"
API_PORT="${API_PORT:-8000}"
WEB_HOST="${WEB_HOST:-127.0.0.1}"
WEB_PORT="${WEB_PORT:-3000}"

cleanup() {
  local exit_code=$?

  if [[ -n "${WEB_PID:-}" ]] && kill -0 "$WEB_PID" 2>/dev/null; then
    kill "$WEB_PID" 2>/dev/null || true
  fi

  if [[ -n "${API_PID:-}" ]] && kill -0 "$API_PID" 2>/dev/null; then
    kill "$API_PID" 2>/dev/null || true
  fi

  wait "${WEB_PID:-}" 2>/dev/null || true
  wait "${API_PID:-}" 2>/dev/null || true

  exit "$exit_code"
}

trap cleanup EXIT INT TERM

echo "Starting backend on http://${API_HOST}:${API_PORT}"
(
  cd "$ROOT_DIR"
  make run-api PORT="$API_PORT"
) &
API_PID=$!

echo "Starting frontend on http://${WEB_HOST}:${WEB_PORT}"
(
  cd "$ROOT_DIR/apps/web"
  HOST="$WEB_HOST" npm run dev -- -H "$WEB_HOST" -p "$WEB_PORT"
) &
WEB_PID=$!

echo
echo "DocFlow Agent is starting."
echo "Backend:  http://${API_HOST}:${API_PORT}"
echo "Frontend: http://${WEB_HOST}:${WEB_PORT}"
echo "Press Ctrl+C to stop both services."
echo

exit_code=0

while kill -0 "$API_PID" 2>/dev/null && kill -0 "$WEB_PID" 2>/dev/null; do
  sleep 1
done

if ! kill -0 "$API_PID" 2>/dev/null; then
  wait "$API_PID" 2>/dev/null || exit_code=$?
  if kill -0 "$WEB_PID" 2>/dev/null; then
    kill "$WEB_PID" 2>/dev/null || true
  fi
fi

if ! kill -0 "$WEB_PID" 2>/dev/null; then
  wait "$WEB_PID" 2>/dev/null || true
  if kill -0 "$API_PID" 2>/dev/null; then
    kill "$API_PID" 2>/dev/null || true
  fi
fi

exit "$exit_code"
