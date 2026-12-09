#!/usr/bin/env bash
# Re-run a pipeline stage until a full pass finishes with no failed request.
# Completed requests are cached by request hash, so each pass only retries what is missing
# (e.g. after HTTP 429/503 from a free-tier API).
#   scripts/run_until_complete.sh judge-passages --judge haiku --workers 4
set -u
cd "$(dirname "$0")/.."
pause="${PAUSE_SECONDS:-300}"
for pass in $(seq 1 "${MAX_PASSES:-50}"); do
  echo "=== pass $pass: $* ($(date -u +%FT%TZ))"
  last=$(.venv/bin/python -m algorag.pipeline "$@" 2>&1 | tee /dev/stderr | grep -E "done, [0-9]+ failed" | tail -1)
  echo "last: ${last:-<no requests>}"
  if [ -z "$last" ] || echo "$last" | grep -q " 0 failed"; then
    echo "=== complete"; exit 0
  fi
  sleep "$pause"
done
echo "=== gave up after ${MAX_PASSES:-50} passes"; exit 1
