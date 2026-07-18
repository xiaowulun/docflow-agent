#!/usr/bin/env bash

set -euo pipefail

API_PORT="${API_PORT:-8000}"
WEB_PORT="${WEB_PORT:-3000}"

collect_pids() {
  local port="$1"
  lsof -tiTCP:"$port" -sTCP:LISTEN 2>/dev/null || true
}

PIDS="$(
  {
    collect_pids "$WEB_PORT"
    collect_pids "$API_PORT"
  } | sort -u
)"

if [[ -z "$PIDS" ]]; then
  echo "No listening frontend/backend processes found on ports ${WEB_PORT} and ${API_PORT}."
  exit 0
fi

echo "Stopping processes on ports ${WEB_PORT} and ${API_PORT}: ${PIDS//$'\n'/ }"

while IFS= read -r pid; do
  [[ -z "$pid" ]] && continue
  kill "$pid" 2>/dev/null || true
done <<< "$PIDS"

for _ in {1..10}; do
  still_running=0
  while IFS= read -r pid; do
    [[ -z "$pid" ]] && continue
    if kill -0 "$pid" 2>/dev/null; then
      still_running=1
      break
    fi
  done <<< "$PIDS"

  if [[ "$still_running" -eq 0 ]]; then
    echo "All target processes stopped."
    exit 0
  fi

  sleep 1
done

echo "Some processes did not exit after SIGTERM; sending SIGKILL."
while IFS= read -r pid; do
  [[ -z "$pid" ]] && continue
  kill -9 "$pid" 2>/dev/null || true
done <<< "$PIDS"

echo "Stop request finished."
