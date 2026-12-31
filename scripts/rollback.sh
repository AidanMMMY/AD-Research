#!/usr/bin/env bash
# ============================================================
# AD-Research 一键安全回滚脚本
# 用法：./scripts/rollback.sh <git-rev-before>
#
#   <git-rev-before>   要回退到的 commit hash（短 / 长均可）
#
# 行为：
#   1. 备份当前 HEAD 到 /var/log/ad-research/rollback-YYYYMMDD-HHMMSS.log
#      并通过 rollback-latest.log 软链接指向最新日志
#   2. 将当前 HEAD 写入 /var/log/ad-research/previous_head-YYYYMMDD-HHMMSS.txt
#      并通过 previous_head 软链接指向最新快照，便于后续自动回滚读取
#   3. git reset --hard 到目标 commit
#   4. 切换 docker 镜像 tag：ad-research:${TARGET_SHA} → ad-research:latest
#   5. 重新启动 backend / celery-worker / nginx
#   6. 容器内健康检查 60s，要求 /health status=ok
#   7. 输出变更摘要
#
# 失败处理：
#   任何阶段出错即退出，明确给出「回滚失败」提示，
#   并指引管理员跑 update.sh 重新拉取 main。
# ============================================================

set -euo pipefail

# ── 参数与环境 ──
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="${PROJECT_ROOT:-/opt/ad-research}"
COMPOSE_DIR="${PROJECT_ROOT}/deploy/aliyun-ecs"
COMPOSE_FILE="${COMPOSE_DIR}/docker-compose.yml"
ROLLBACK_LOG_DIR="/var/log/ad-research"
ROLLBACK_LOG=""
ROTATE_HELPER="${SCRIPT_DIR}/rotate-log.sh"
BACKEND_CONTAINER="alloyresearch-backend"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

log_info()  { echo -e "${GREEN}[INFO]${NC}  $1"; }
log_warn()  { echo -e "${YELLOW}[WARN]${NC}  $1"; }
log_error() { echo -e "${RED}[ERROR]${NC} $1"; }
log_step()  { echo -e "\n${GREEN}━━━ $1 ━━━${NC}"; }

# ── Help ──
if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ] || [ "$#" -lt 1 ]; then
    echo "用法: $0 <git-rev-before>"
    echo ""
    echo "  <git-rev-before>   要回退到的 commit hash（短 / 长均可）"
    echo ""
    echo "环境变量:"
    echo "  PROJECT_ROOT       项目根目录（默认 /opt/ad-research）"
    echo ""
    echo "示例:"
    echo "  $0 a5384a4"
    echo "  $0 a5384a4f3c1d9b8e7a2c4f6d8e9f0a1b2c3d4e5f"
    echo ""
    exit 0
fi

TARGET="$1"

# ── 前置检查 ──
log_step "回滚前置检查"

if [ ! -d "$PROJECT_ROOT" ]; then
    log_error "项目目录不存在：$PROJECT_ROOT（可用 PROJECT_ROOT=... 覆盖）"
    exit 1
fi

if [ ! -d "$PROJECT_ROOT/.git" ]; then
    log_error "未检测到 git 仓库：$PROJECT_ROOT/.git"
    exit 1
fi

if ! command -v git > /dev/null 2>&1; then
    log_error "未检测到 git 命令"
    exit 1
fi

if ! command -v docker > /dev/null 2>&1; then
    log_error "未检测到 docker 命令"
    exit 1
fi

if [ ! -f "$COMPOSE_FILE" ]; then
    log_error "compose 文件不存在：$COMPOSE_FILE"
    exit 1
fi

# 校验目标 commit 是否存在
if ! git -C "$PROJECT_ROOT" rev-parse --verify "$TARGET" > /dev/null 2>&1; then
    log_error "目标 commit 不存在或无法解析：$TARGET"
    log_info "提示：先在服务器上 git fetch origin main，确保目标 hash 已知"
    exit 1
fi

PREV=$(git -C "$PROJECT_ROOT" rev-parse HEAD)
TARGET_FULL=$(git -C "$PROJECT_ROOT" rev-parse "$TARGET")
TARGET_SHA="${TARGET_FULL:0:7}"

if [ "$PREV" = "$TARGET_FULL" ]; then
    log_warn "当前 HEAD 已是目标 commit，无需回滚：${TARGET_SHA}"
    exit 0
fi

log_info "当前 HEAD: ${PREV:0:7}"
log_info "目标 commit: ${TARGET_SHA}"

# Check the target before changing the checkout, tags or live services.
bash "$COMPOSE_DIR/check-jobs.sh"
if ! docker image inspect "ad-research:$TARGET_SHA" >/dev/null 2>&1; then
    log_info "本地没有目标镜像，先隔离构建目标版本"
    git -C "$PROJECT_ROOT" archive "$TARGET_FULL" Dockerfile .dockerignore web app alembic alembic.ini pyproject.toml poetry.lock scripts |
        docker build --build-arg "GIT_SHA=$TARGET_SHA" -t "ad-research:$TARGET_SHA" -
fi
bash "$COMPOSE_DIR/check-rollback.sh" "ad-research:$TARGET_SHA"
git -C "$PROJECT_ROOT" diff --quiet HEAD -- || { log_error "存在未提交变更，保留现场"; exit 1; }

# ── 1. 备份当前 HEAD / 准备回滚日志 ──
log_step "1/5 备份当前 HEAD"

if ROLLBACK_LOG=$(bash "${ROTATE_HELPER}" "${ROLLBACK_LOG_DIR}" "rollback" "log" "rollback-latest.log" 10 2>/dev/null); then
    # 同时记录本次回滚前的 HEAD 作为 previous_head 快照
    if PREVIOUS_HEAD_LOG=$(bash "${ROTATE_HELPER}" "${ROLLBACK_LOG_DIR}" "previous_head" "txt" "previous_head" 10 2>/dev/null); then
        echo "${PREV}" > "${PREVIOUS_HEAD_LOG}"
    fi
else
    log_warn "无法创建 ${ROLLBACK_LOG_DIR}，回滚日志将写入 /tmp"
    ROLLBACK_LOG="/tmp/ad-research-rollback-latest.log"
    mkdir -p "$(dirname "${ROLLBACK_LOG}")" 2>/dev/null || true
fi

{
    echo "============================================"
    echo "rollback timestamp: $(date -Iseconds 2>/dev/null || date)"
    echo "rollback target:    ${TARGET_FULL}"
    echo "rollback previous:  ${PREV}"
    echo "rollback operator:  ${USER:-unknown}"
    echo "log file:           ${ROLLBACK_LOG}"
    echo "============================================"
    echo ""
    echo "[git status before rollback]"
    git -C "$PROJECT_ROOT" status --short || true
    echo ""
    echo "[git log PREV..TARGET]"
    git -C "$PROJECT_ROOT" log --oneline "${PREV}..${TARGET_FULL}" || true
} >> "$ROLLBACK_LOG" 2>&1

log_info "回滚日志写入：$ROLLBACK_LOG"

# A deferred deployment must not restart its still-serving scheduler via rollback.
# Probe after a possibly slow image build, before changing checkout or containers.
bash "$COMPOSE_DIR/wait-for-dispatch.sh"
bash "$COMPOSE_DIR/wait-for-tasks.sh" 30 handoff

# ── 2. git reset --hard ──
log_step "2/5 git reset --hard 到目标 commit"

if ! git -C "$PROJECT_ROOT" reset --hard "$TARGET_FULL" 2>&1 | tee -a "$ROLLBACK_LOG"; then
    log_error "git reset --hard 失败，仓库可能处于不一致状态"
    log_error "请人工检查：cd $PROJECT_ROOT && git status"
    log_error "或重新跑 update.sh 拉回 main"
    exit 1
fi

# ── 3. 切换镜像 tag 并重启服务 ──
log_step "3/5 切换镜像并重启服务"

docker tag "ad-research:${TARGET_SHA}" ad-research:latest
export GIT_SHA="${TARGET_SHA}"

# Worker 已在 2026-07 拆分为 indicator / cninfo 两个服务（rollback 曾引用
# 不存在的 celery-worker 导致自动回滚永远失败——deploy audit 2026-08-06）。
_WORKERS="celery-worker-indicator celery-worker-cninfo"
if ! (cd "$COMPOSE_DIR" && docker compose up -d --no-deps --force-recreate --wait --wait-timeout 180 backend && \
      docker compose up -d --no-deps --force-recreate $_WORKERS nginx) 2>&1 | tee -a "$ROLLBACK_LOG"; then
    log_error "docker compose 重启失败"
    log_error "回滚失败：请人工检查后跑 update.sh 重新同步到 main"
    exit 1
fi

# ── 4. 健康检查 60s ──
log_step "4/5 健康检查（最多 60s）"

HEALTH_OK=false
for i in $(seq 1 30); do
    _status=$(docker exec "${BACKEND_CONTAINER}" python -c "
import urllib.request, json
try:
    r = json.loads(urllib.request.urlopen('http://localhost:8000/health', timeout=5).read())
    print(r.get('status', 'unknown') if r.get('git_sha') == '$TARGET_SHA' else 'unexpected_version')
except Exception:
    print('err')
" 2>/dev/null || echo "err")
    if [ "${_status}" = "ok" ]; then
        log_info "Backend /health status=ok ✓（第 ${i} 次探测）"
        HEALTH_OK=true
        break
    fi
    sleep 2
done

if [ "$HEALTH_OK" = false ]; then
    log_error "Backend 健康检查超时（60s）"
    log_error "回滚失败：容器起来了但 /health 未就绪"
    log_error "请查看：docker compose -f ${COMPOSE_FILE} logs backend --tail 100"
    log_error "可手动跑：bash ${PROJECT_ROOT}/deploy/aliyun-ecs/update.sh"
    exit 1
fi

# The target checkout may predate the rollout profile. Only remove our own
# temporary service after nginx was recreated and the previous API is healthy.
if [[ "$(docker inspect -f '{{index .Config.Labels "com.docker.compose.service"}}' alloyresearch-rollout 2>/dev/null || true)" == rollout ]]; then
    docker stop -t 30 alloyresearch-rollout && docker rm alloyresearch-rollout || true
fi

# ── 5. 输出 release notes ──
log_step "5/5 回滚完成 — 变更摘要"

{
    echo ""
    echo "[release notes]"
    echo "PREV:  ${PREV}"
    echo "TARGET: ${TARGET_FULL}"
    echo ""
    git -C "$PROJECT_ROOT" log --oneline "${PREV}..${TARGET_FULL}" || echo "(无法生成 release notes)"
} | tee -a "$ROLLBACK_LOG"

NEW_HEAD=$(git -C "$PROJECT_ROOT" rev-parse HEAD)
log_info "当前 HEAD 已变为：${NEW_HEAD:0:7}"

echo ""
echo "  ✅ 回滚完成"
echo "  📋 日志位置：$ROLLBACK_LOG"
echo "  🔍 容器状态：docker ps | grep ${BACKEND_CONTAINER}"
echo ""
echo "  如需重新拉回 main:"
echo "    bash ${PROJECT_ROOT}/deploy/aliyun-ecs/update.sh"
echo ""
