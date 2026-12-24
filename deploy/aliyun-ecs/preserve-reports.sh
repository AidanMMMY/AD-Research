#!/usr/bin/env bash
# Run after stopping the writers, before deleting old containers. A failed
# migration must leave both the stopped container and the archive available.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
# Compose ps -a includes one-off jobs (e.g. an indicator backfill). Only
# the long-lived backend in this project owns the legacy reports directory.
container=$(docker compose ps -a --format '{{.Name}}' backend | awk '$0 == "alloyresearch-backend" {print $0}')
if [ -z "$container" ]; then
    exit 0
fi
mounted=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/app/reports"}}{{.Name}}{{end}}{{end}}' "$container")
if [[ "$mounted" == *_reports_data ]]; then
    exit 0
fi
backup_dir="${REPORT_BACKUP_DIR:-/var/backups/alloyresearch}"
mkdir -p "$backup_dir"
archive=$(mktemp "$backup_dir/reports.XXXXXXXX")
echo "[INFO] 保存旧版报告归档至 $archive"
docker cp "$container:/app/reports/." - > "$archive"
tar -tf "$archive" >/dev/null
# Never overwrite an unrelated report. Re-running with the same files is safe.
docker compose run --rm --no-deps -T --entrypoint python backend -c '
import pathlib, shutil, sys, tarfile
root = pathlib.Path("/app/reports")
if not root.is_mount():
    raise SystemExit("Missing report volume")
with tarfile.open(fileobj=sys.stdin.buffer, mode="r|*") as archive:
    for member in archive:
        if member.isdir():
            continue
        name = pathlib.PurePosixPath(member.name)
        if not member.isfile() or name.is_absolute() or ".." in name.parts:
            raise SystemExit("Unexpected report archive member")
        dest = root / name
        if dest.is_symlink() or not dest.resolve().is_relative_to(root):
            raise SystemExit("Invalid report destination")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with archive.extractfile(member) as source:
            if dest.exists():
                with dest.open("rb") as prior:
                    while True:
                        chunk = source.read(65536)
                        if chunk != prior.read(65536):
                            raise SystemExit("Existing report differs from archived file")
                        if not chunk:
                            break
            else:
                with dest.open("xb") as target:
                    shutil.copyfileobj(source, target)
' < "$archive"
