#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
jobs=$(docker compose ps -a --status running --format '{{.Name}}' backend celery-worker-indicator celery-worker-cninfo |
    awk '!/^(alloyresearch-backend|alloyresearch-celery-worker-indicator|alloyresearch-celery-worker-cninfo)$/ {print $0}')
if [ -n "$jobs" ]; then
    echo "[WARN] 仍有临时任务在运行，稍后再部署。$jobs" >&2
    exit 75
fi
