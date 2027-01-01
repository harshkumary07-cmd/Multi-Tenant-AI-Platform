#!/usr/bin/env bash
# Public health is liveness only. Readiness checks storage using the running worker.
set -euo pipefail
curl --fail --silent --max-time 6 "http://127.0.0.1:${APP_PORT:-8000}/ready" >/dev/null
