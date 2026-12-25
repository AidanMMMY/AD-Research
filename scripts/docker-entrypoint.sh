#!/bin/sh
# ============================================================
# AD-Research backend/celery entrypoint
#
# Responsibilities:
#   1. Ensure runtime directories are writable by the app user.
#   2. For the default uvicorn CMD: rsync frontend dist + run alembic upgrade.
#   3. Drop privileges and exec the provided command as `app`.
# ============================================================

set -e

# Make sure runtime directories are writable.
mkdir -p /app/web/dist /app/reports "${CNINFO_PDF_DIR:-/data/alloy-research/cninfo_pdfs}"
chown -R app:app /app/web/dist /app/web/dist-image /app/reports "${CNINFO_PDF_DIR:-/data/alloy-research/cninfo_pdfs}" 2>/dev/null || true
chmod -R u+w "${CNINFO_PDF_DIR:-/data/alloy-research/cninfo_pdfs}" 2>/dev/null || true

# Default CMD is uvicorn: prepare frontend dist and run migrations.
if [ "$1" = "uvicorn" ]; then
    alembic upgrade head
    # Stage hashed chunks first and atomically publish the entry page last.
    # Leave old chunks for open tabs, pruning only retired assets on later releases.
    rsync -a --exclude=/index.html --exclude=/assets/ --delete /app/web/dist-image/ /app/web/dist/
    rsync -a /app/web/dist-image/assets/ /app/web/dist/assets/
    rsync -aI /app/web/dist-image/index.html /app/web/dist/index.html
    find /app/web/dist/assets -type f -mtime +2 -exec sh -c '
        for path do
            test -e "/app/web/dist-image/assets/${path#/app/web/dist/assets/}" || rm -f "$path"
        done
    ' sh {} +
fi

exec gosu app "$@"
