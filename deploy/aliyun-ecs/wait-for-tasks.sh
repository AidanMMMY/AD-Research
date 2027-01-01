#!/usr/bin/env bash
# Never stop a live worker in the middle of an indicator or document batch.
# Probe from a worker so rollback can run even when the backend fails to boot.
set -euo pipefail
workers=$(docker ps --format '{{.Names}}' | awk '/^alloyresearch-celery-worker-(indicator|cninfo)$/')
if [[ -z "$workers" ]]; then exit 0; fi
probe=$(head -n 1 <<< "$workers")
count=$(wc -l <<< "$workers")
docker exec -i --user app "$probe" python - "$count" "${1:-0}" "${2:-workers}" <<'PY'
import sys, time
from app.core.celery_app import celery_app

expected, wait_seconds = map(int, sys.argv[1:3])
handoff = sys.argv[3] == "handoff"
if handoff:
    from app.core.redis_client import get_redis_client
    from app.services.llm.trial import PREFIX
    redis = get_redis_client()

deadline = time.monotonic() + wait_seconds
while True:
    replies = celery_app.control.inspect(timeout=3).active() or {}
    active = sum(len(tasks) for tasks in replies.values())
    print(f"[INFO] Celery responses={len(replies)}/{expected} active={active}", flush=True)
    # Celery cannot see scheduler-owned translations or digest leases.
    # Only observe. Never unlock, cancel or replay the old invocation.
    busy = handoff and redis.exists("lock:m3_scheduled_news", "lock:daily_digest", PREFIX + "inflight",
                                    "lock:ashare_archive", "lock:a_stock_daily_pipeline",
                                    "lock:a_stock_fundamental_pipeline", "lock:futures_daily",
                                    "lock:etf_holdings", "lock:etf_holdings_quarterly",
                                    "lock:futures_contracts_refresh", "lock:futures_refresh",
                                    "lock:monthly_opportunity_radar", "lock:quarterly_opportunity_radar",
                                    "lock:shfe_supplement", "lock:daily_pipeline")
    if busy:
        print("[INFO] Waiting for active generation leases", flush=True)
    if len(replies) >= expected and active == 0 and not busy:
        break
    if time.monotonic() >= deadline:
        print("[WARN] Workers busy or unavailable, leaving containers in place", flush=True)
        sys.exit(75)
    time.sleep(2 if busy else 12)
PY
