#!/usr/bin/env bash
# Sourced by update.sh under the deployment flock. The temporary API has no
# host ports, scheduler, migration entrypoint or writable web volume.
resolve_serving_commit() {
    # The checkout can already point at a failed build. Prefer the image
    # serving requests when a release is retried with a newer checkout.
    local image ref
    image=$(docker inspect -f '{{.Config.Image}}' "$BACKEND_CONTAINER" 2>/dev/null || true)
    ref="${DEPLOY_PREVIOUS_SHA:-}"
    if [[ "$image" =~ ^ad-research:([0-9a-f]{7,40})$ ]]; then
        ref="${BASH_REMATCH[1]}"
    fi
    if [[ "$ref" =~ ^[0-9a-f]{7,40}$ ]]; then
        git -C "$PROJECT_ROOT" rev-parse --short --verify "$ref^{commit}"
    fi
}

schema_switch_mode() {
    # The runner starts inside deploy/aliyun-ecs. Pathspecs must be relative
    # to the repository root. A git error must never authorize a cutover.
    local rc
    if [[ -z "$1" ]]; then
        echo migration
    elif git -C "$PROJECT_ROOT" diff --quiet "$1" HEAD -- alembic alembic.ini; then
        echo rolling
    else
        rc=$?
        if [[ "$rc" != 1 ]]; then return "$rc"; fi
        echo migration
    fi
}

check_upgrade_path() {
    # Validate the target migration graph offline. The backend entrypoint
    # remains the only process allowed to run alembic upgrade.
    local current
    current=$(docker exec alloyresearch-postgres sh -c \
        'psql -XAt -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT version_num FROM alembic_version"')
    if [[ ! "$current" =~ ^[a-zA-Z0-9_]+$ ]]; then
        echo "[ERROR] 无法确定唯一数据库版本，取消切换" >&2
        return 1
    fi
    docker run --rm --network none --user app --entrypoint python "$1" -c '
import sys
from alembic.config import Config
from alembic.script import ScriptDirectory
scripts = ScriptDirectory.from_config(Config("alembic.ini"))
head = scripts.get_current_head()
if not head or not any(r.revision == sys.argv[1] for r in scripts.iterate_revisions(head, "base")):
    raise SystemExit("No forward migration path from database to image")
print("[INFO] 已核对数据库升级路径", sys.argv[1], "->", head)
' "$current"
}

backend_ready() {
    docker exec "$1" python -c '
import json, sys, urllib.request
with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=4) as resp:
    h = json.load(resp)
sys.exit(0 if h.get("status") == "ok" and h.get("ready") is True and h.get("git_sha") == sys.argv[1] else 1)
' "$GIT_SHA" >/dev/null 2>&1
}

wait_ready() {
    local deadline=$((SECONDS + $2))
    while (( SECONDS < deadline )); do
        if backend_ready "$1"; then return 0; fi
        sleep 2
    done
    echo "[ERROR] $1 未在 $2 秒内就绪，期望版本 $GIT_SHA" >&2
    return 1
}

check_route() {
    # Loopback only. Do not rely on a reload command returning successfully:
    # both containers can report the same SHA and old nginx workers can drain.
    python3 - "$1" "$2" <<'PY'
import json, sys, urllib.request
try:
    with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=3) as r:
        slot = r.headers.get("X-Deployment-Target")
        body = json.load(r)
    ok = slot == sys.argv[1] and body.get("status") == "ok" and body.get("ready") is True
    ok = ok and (not sys.argv[2] or body.get("git_sha") == sys.argv[2])
except Exception:
    ok = False
sys.exit(0 if ok else 1)
PY
}

route_to() {
    local slot=$1 sha=$2
    case "$slot" in rollout|backend) ;; *) return 2;; esac
    docker exec alloyresearch-nginx sh -ec '
        conf=/etc/nginx/alloy-route.inc
        if [ "$1" = rollout ]; then
            echo "set \$deployment_target rollout;" > "$conf.tmp"
            mv "$conf.tmp" "$conf"
        else
            rm -f "$conf"
        fi
        nginx -t && nginx -s reload
    ' sh "$slot" || return 1
    for _ in {1..15}; do
        if check_route "$slot" "$sha"; then
            echo "[INFO] Nginx 已确认 $slot 版本 ${sha:-previous}"
            return 0
        fi
        sleep 1
    done
    echo "[ERROR] Nginx 未确认目标 $slot" >&2
    return 1
}

remove_rollout() {
    docker compose --profile rollout stop -t 30 rollout && docker compose --profile rollout rm -f rollout
}

rollout_cleanup() {
    # If the primary failed to start, keep the verified standby serving through
    # the automatic retry or rollback. Never tear down the only healthy route.
    if [[ "$routing" == standby ]]; then
        if ! backend_ready "$BACKEND_CONTAINER" && check_route rollout "$GIT_SHA"; then
            echo "[WARN] 主服务未就绪，临时后端继续服务，等待重试或回滚"
            return
        fi
        if ! route_to backend ""; then
            route_to rollout "$GIT_SHA" || true
            return
        fi
    fi
    remove_rollout || true
}

prepare_rollout() {
    # Nginx config is a single-file bind mount. Recreate only on config change,
    # after validation, while the current backend still serves traffic.
    if ! docker exec alloyresearch-nginx cat /etc/nginx/conf.d/default.conf | cmp -s nginx.conf -; then
        docker compose run --rm --no-deps -T --entrypoint nginx nginx -t
        docker compose up -d --no-deps --force-recreate nginx
    else
        docker compose up -d --no-deps nginx
    fi
    # A timed-out attempt may already be serving the same deployment.
    if check_route rollout "$GIT_SHA"; then
        routing=standby
        trap rollout_cleanup EXIT
        return
    fi
    for _ in {1..15}; do
        if check_route backend ""; then break; fi
        sleep 1
    done
    check_route backend "" || { echo "[ERROR] 当前主服务未就绪，保留现状"; return 1; }
    routing=primary
    trap rollout_cleanup EXIT
    docker compose --profile rollout up -d --no-deps --force-recreate rollout
    wait_ready alloyresearch-rollout 100
    bash "$SCRIPT_DIR/check-jobs.sh"
    routing=standby
    route_to rollout "$GIT_SHA"
}
