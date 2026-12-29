#!/usr/bin/env bash
# Docker HEALTHCHECK script.
# Returns 0 (healthy) or 1 (unhealthy).
set -euo pipefail
curl -f "http://localhost:${APP_PORT:-8000}/health" \
  --silent --max-time 2 --output /dev/null
# Read-only checks in a separate process. Do not expose dependency details publicly.
python - <<'PY'
import os
import sqlite3
from pathlib import Path
from urllib.request import urlopen

from redis import Redis

path = Path(os.getenv("AUTH_DATABASE_PATH", "data/auth.sqlite3")).resolve()
with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1) as db:
    db.execute("SELECT 1 FROM memberships LIMIT 1")
host = os.getenv("CHROMA_HOST", "localhost")
port = int(os.getenv("CHROMA_PORT", "8001"))
with urlopen(f"http://{host}:{port}/api/v1/heartbeat", timeout=1) as response:
    if response.status != 200:
        raise SystemExit(1)
if not Redis(host=os.getenv("REDIS_HOST", "localhost"), port=int(os.getenv("REDIS_PORT", "6379")),
             socket_connect_timeout=1, socket_timeout=1).ping():
    raise SystemExit(1)
PY
