#!/usr/bin/env bash
# The entrypoint runs alembic upgrade head, even on a rollback. An older
# image cannot start against an unknown revision. Never downgrade live data.
set -euo pipefail
image=${1:?pass the immutable rollback image tag}
current=$(docker exec alloyresearch-postgres sh -c \
    'psql -XAt -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT version_num FROM alembic_version"')
target=$(docker run --rm --network none --user app --entrypoint python "$image" -c '
from alembic.config import Config
from alembic.script import ScriptDirectory
print(ScriptDirectory.from_config(Config("alembic.ini")).get_current_head() or "")
')
if [[ ! "$current" =~ ^[a-zA-Z0-9_]+$ || "$current" != "$target" ]]; then
    echo "[ERROR] 数据库版本 $current 与目标镜像版本 $target 不同，已停止自动回滚。请使用兼容当前数据库的镜像。" >&2
    exit 1
fi
echo "[INFO] 目标镜像迁移版本已核对 $current"
