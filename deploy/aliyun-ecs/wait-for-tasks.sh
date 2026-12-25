#!/usr/bin/env bash
# Never stop a live worker in the middle of an indicator or document batch.
# Probe from a worker so rollback can run even when the backend fails to boot.
set -euo pipefail
workers=$(docker ps --format '{{.Names}}' | awk '/^alloyresearch-celery-worker-(indicator|cninfo)$/')
if [[ -z "$workers" ]]; then exit 0; fi
probe=$(head -n 1 <<< "$workers")
count=$(wc -l <<< "$workers")
docker exec -i --user app "$probe" python - "$count" "${1:-0}" <<'PY'
import sys, time
from app.core.celery_app import celery_app

expected, wait_seconds = map(int, sys.argv[1:])
deadline = time.monotonic() + wait_seconds
while True:
    replies = celery_app.control.inspect(timeout=3).active() or {}
    active = sum(len(tasks) for tasks in replies.values())
    print(f"[INFO] Celery responses={len(replies)}/{expected} active={active}", flush=True)
    if len(replies) >= expected and active == 0:
        break
    if time.monotonic() >= deadline:
        print("[WARN] Workers busy or unavailable, leaving containers in place", flush=True)
        sys.exit(75)
    time.sleep(12)
PY
