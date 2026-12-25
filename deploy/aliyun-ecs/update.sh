#!/usr/bin/env bash
set -euo pipefail

# ============================================================
# 阿里云 ECS 更新脚本 — 热更新服务
# 用法：./update.sh [--no-db] [--frontend-only]
#   --no-db           跳过数据库迁移校验（backend 入口仍会执行迁移）
#   --frontend-only   仅更新前端（跳过后端镜像重编译，更快）
#
# 注意：
#   代码同步由调用方（如 GitHub Actions deploy.yml）负责。本脚本只读取
#   当前 HEAD 并构建镜像。backend 容器入口是唯一的 alembic 升级执行点。
# ============================================================

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

log_info()  { echo -e "${GREEN}[INFO]${NC}  $1"; }
log_warn()  { echo -e "${YELLOW}[WARN]${NC}  $1"; }
log_error() { echo -e "${RED}[ERROR]${NC} $1"; }
log_step()  { echo -e "\n${GREEN}━━━ $1 ━━━${NC}"; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
ENV_FILE="${SCRIPT_DIR}/.env"
DEPLOY_LOG_DIR="/var/log/ad-research"
ROTATE_HELPER="${PROJECT_ROOT}/scripts/rotate-log.sh"

DEPLOY_LOG=""
if DEPLOY_LOG=$(bash "${ROTATE_HELPER}" "${DEPLOY_LOG_DIR}" "deploy" "log" "deploy-latest.log" 10 2>/dev/null); then
    :
else
    echo "[WARN] 无法创建 ${DEPLOY_LOG_DIR}，deploy 日志将写入 /tmp/ad-research-deploy-latest.log" >&2
    DEPLOY_LOG="/tmp/ad-research-deploy-latest.log"
fi
# 后续所有 stdout/stderr 同时写入 deploy 日志
exec > >(tee -a "${DEPLOY_LOG}") 2>&1

log_info "deploy 日志: ${DEPLOY_LOG}"

# ============================================================
# 4.5 Race-condition 防护：手动/自动 deploy 互斥
# ============================================================
# 背景：
#   早期版本曾出现 "auto deploy 触发时刚好有人在跑 FORCE=1" 的
#   race condition，导致 alembic upgrade / docker compose up -d
#   互相覆盖，容器处于 restart loop。
#
# 机制：
#   - MANUAL_LOCK（/var/run/ad-research-manual-deploy.lock）
#       由 "FORCE=1 ./update.sh" 创建；auto deploy 检测到就退出，
#       等于把升级通道让给人为操作。
#   - AUTO_LOCK（/var/run/ad-research-auto-deploy.lock）
#       仅用于诊断，方便排查 "有谁在跑 auto deploy"。
#
# 约束：
#   - 锁文件仅是软互斥，不阻塞重新尝试（auto deploy 跑完即清理）。
#   - 用 trap 确保异常退出也能 rm 锁。
#   - 必须在 log_info/log_warn 定义之后执行，否则 FORCE=1 时会报
#     "command not found"。
# ============================================================
# ── 4.5 Race-condition 防护：自动/手动 deploy 互斥 ──
# 背景：
#   旧实现用两个独立锁文件 + 两个 trap，第二个 trap 会覆盖第一个，
#   导致 FORCE=1 的自动 deploy 遗留永久手动锁；且逻辑上把"手动锁"
#   与"FORCE=1"混用，auto/manual 互斥形同虚设。
#
# 机制：
#   使用 flock 做真正的跨进程互斥锁。无论手动还是自动 deploy，
#   启动时尝试获取 /var/run/ad-research-deploy.lock 的非阻塞排他锁；
#   获取失败说明已有其他 deploy 在运行，立即退出让路。
#   Keep the inode stable. Closing the descriptor releases flock on exit.
LOCK_FILE="${LOCK_FILE:-/var/run/ad-research-deploy.lock}"
mkdir -p "$(dirname "$LOCK_FILE")"
exec 200>>"$LOCK_FILE"
if ! flock -n 200; then
    log_error "另一个部署进程仍在运行，稍后重试"
    exit 75
fi
echo "$$ $(date -Iseconds 2>/dev/null || date) $0 FORCE=${FORCE:-0} HOST=$(hostname)" >&200
log_info "已获取 deploy 互斥锁: ${LOCK_FILE}"

NO_DB=false
FRONTEND_ONLY=false

for arg in "$@"; do
    case "$arg" in
        --no-db)          NO_DB=true ;;
        --frontend-only)  FRONTEND_ONLY=true ;;
        -h|--help)
            echo "用法: ./update.sh [选项]"
            echo ""
            echo "选项:"
            echo "  --no-db           跳过数据库迁移（迁移由 backend 启动时自动执行）"
            echo "  --frontend-only   仅更新前端（不重编译 Python 镜像）"
            echo ""
            echo "示例:"
            echo "  ./update.sh                     # 完整更新"
            echo "  ./update.sh --frontend-only     # 前端热更（30s 内完成）"
            exit 0
            ;;
    esac
done

# 检查 .env 文件
if [ ! -f "$ENV_FILE" ]; then
    log_error "未找到 .env 文件，请先运行 deploy.sh 完成首次部署"
    log_info "预期路径: ${ENV_FILE}"
    exit 1
fi

# 加载 .env
set -a; source "$ENV_FILE"; set +a

# 读取当前代码版本（由调用方负责同步）
GIT_SHA=$(git rev-parse --short HEAD)
log_info "当前部署版本: ${GIT_SHA}"
export GIT_SHA

# 记录部署前 HEAD（previous_head），与 rollback.sh 保持一致的命名/轮换策略
if [ -n "${DEPLOY_PREVIOUS_SHA:-}" ]; then
    log_info "沿用工作流同步前版本: ${DEPLOY_PREVIOUS_SHA}"
elif PREVIOUS_HEAD_LOG=$(bash "${ROTATE_HELPER}" "${DEPLOY_LOG_DIR}" "previous_head" "txt" "previous_head" 10 2>/dev/null); then
    git rev-parse HEAD > "${PREVIOUS_HEAD_LOG}"
    log_info "previous_head 已写入: ${PREVIOUS_HEAD_LOG}"
fi

# ── 1. 构建镜像 ──
log_step "1/4 构建镜像"
cd "$SCRIPT_DIR"

if [ "$FRONTEND_ONLY" = true ]; then
    log_info "仅构建前端（--frontend-only）"
    # 利用 Docker 层缓存：只重做前端阶段
    docker compose build backend \
        --build-arg BUILDKIT_INLINE_CACHE=1
else
    log_info "全量重新构建（含 Python 依赖）"
    # ── 4.4 检测"异常短 build"：build < 30s 通常意味着 buildx cache 命中
    # 或镜像根本没被重 build（用过时的 layer）。给操作者一个 WARN。
    # ── 4.7 阿里云 HTTP/2 registry 偶发 RESET_STREAM：首次 build 失败时
    # sleep 5s 重试一次（最多 2 次）。非网络错误（语法/依赖缺失）也会
    # 在第二次失败时立刻冒出来，不会被无谓吞掉 —— `set -e` 会把第二次
    # 的非零退出码直接传给调用方。
    # 同时启用 BuildKit inline cache（--build-arg BUILDKIT_INLINE_CACHE=1），
    # 让后续若切到 cache-from 模式时无需再改脚本即可复用 layer 元数据。
    BUILD_START=$(date +%s)
    _BUILD_ARGS="--no-cache --build-arg BUILDKIT_INLINE_CACHE=1 --build-arg GIT_SHA=${GIT_SHA}"
    if ! docker compose build backend ${_BUILD_ARGS}; then
        log_warn "首次 docker compose build 失败（多为阿里云 registry 抖动），5s 后重试一次"
        sleep 5
        docker compose build backend ${_BUILD_ARGS}
    fi
    BUILD_END=$(date +%s)
    BUILD_ELAPSED=$((BUILD_END - BUILD_START))
    if [ "$BUILD_ELAPSED" -lt 30 ]; then
        log_warn "docker compose build 仅用 ${BUILD_ELAPSED}s，可能未真正重建"
        log_warn "建议检查 docker buildx cache 状态或手动重 build"
    else
        log_info "构建耗时 ${BUILD_ELAPSED}s"
    fi
fi

# A temporary data job can hold locks and partially written batches. Never
# stop it or delete it as an orphan during a deployment.
bash "$SCRIPT_DIR/check-jobs.sh"
bash "$SCRIPT_DIR/wait-for-tasks.sh" 240
source "$SCRIPT_DIR/rollout.sh"
BACKEND_CONTAINER="${BACKEND_CONTAINER:-alloyresearch-backend}"
previous="${DEPLOY_PREVIOUS_SHA:-}"
if [[ -z "$previous" ]]; then
    previous=$(docker inspect -f '{{.Config.Image}}' "$BACKEND_CONTAINER" | sed -n 's/^ad-research://p')
fi
keep_previous=""
if [[ "$previous" =~ ^[0-9a-f]{7,40}$ ]]; then
    keep_previous=$(git rev-parse --short --verify "$previous^{commit}")
fi

log_step "2/4 核对迁移与临时服务"
workers=(celery-worker-indicator celery-worker-cninfo)
stop=(backend "${workers[@]}")
if [[ -n "$keep_previous" ]] && git diff --quiet "$previous" HEAD -- alembic alembic.ini; then
    # Require the actual DB revision to match before any new API serves traffic.
    bash "$SCRIPT_DIR/check-rollback.sh" "ad-research:$GIT_SHA"
    prepare_rollout
else
    log_warn "数据库迁移或基线未知，使用停机切换"
    stop+=(nginx)
fi

log_step "3/4 替换后端和任务进程"
bash "$SCRIPT_DIR/wait-for-tasks.sh" 30
docker compose stop -t 60 "${stop[@]}"
if ! bash "$SCRIPT_DIR/preserve-reports.sh"; then
    log_error "报告归档失败，恢复原容器"
    docker compose start "${stop[@]}" || true
    exit 1
fi
docker compose up -d --no-recreate postgres redis
docker compose up -d --no-deps --force-recreate backend
wait_ready "$BACKEND_CONTAINER" 300
docker tag "ad-research:${GIT_SHA}" ad-research:latest
docker compose up -d --no-deps --force-recreate "${workers[@]}"
if [[ "${routing:-}" == standby ]]; then
    route_to backend "$GIT_SHA"
    routing=primary
    remove_rollout
    trap - EXIT
else
    docker compose up -d --no-deps --force-recreate nginx
fi

# ── 4. 数据库迁移状态校验 ──
# backend 容器入口是唯一的 alembic upgrade head 执行点。这里只做只读校验，
# 如果 current != head 说明入口迁移失败或未执行，必须退出让调用方处理。
if [ "$NO_DB" = false ] && [ "$FRONTEND_ONLY" = false ]; then
    log_step "4/4 数据库迁移状态校验"
    CURRENT_REV=$(docker compose exec -T backend alembic current 2>/dev/null \
        | awk 'NF && $1 !~ /^INFO/ { print $1; exit }' || true)
    HEAD_REV=$(docker compose exec -T backend alembic heads 2>/dev/null \
        | awk '/\(head\)/ { print $1; exit }' || true)

    if [ -n "$CURRENT_REV" ] && [ -n "$HEAD_REV" ] && [ "$CURRENT_REV" = "$HEAD_REV" ]; then
        log_info "alembic current 已等于 head（${HEAD_REV}）"
    else
        log_error "alembic current=${CURRENT_REV:-<empty>} 与 head=${HEAD_REV:-<unknown>} 不一致，backend 入口迁移可能失败"
        exit 1
    fi
else
    log_info "跳过数据库迁移状态校验"
fi

# ── 5. 旧镜像清理（2026-08-06 事故加固）──
# 每次 push 构建 2.67GB 新镜像，旧 sha tag 从不清理 —— 2026-08-05 一天
# 6 次部署 = 16GB 镜像 + 49GB build cache 把 /data 顶到 100%，postgres
# PANIC「No space left on device」全栈停摆。此后每次成功部署后保留
# 当前 sha + latest 及前一发布版本，其余 ad-research:* 旧镜像全部删除；build cache
# 只清 72h+。best-effort：清理失败绝不阻塞部署（|| true 兜底）。
log_step "5/5 旧镜像与构建缓存清理"
docker images --format '{{.Repository}}:{{.Tag}}' \
    | grep '^ad-research:' \
    | grep -vE "^ad-research:(${GIT_SHA}|latest|${keep_previous})$" \
    | xargs -r docker rmi >/dev/null 2>&1 || true
docker builder prune -f --filter until=72h >/dev/null 2>&1 || true
log_info "旧镜像/缓存清理完成（保留 ${GIT_SHA} + latest，回退版本 ${keep_previous:-无}）"

# ── 完成 ──
log_step "更新完成"
public_ip=$(curl -sf http://100.100.100.200/latest/meta-data/eipv4 2>/dev/null || \
            curl -sf http://100.100.100.200/latest/meta-data/public-ipv4 2>/dev/null || \
            echo "YOUR_SERVER_IP")

echo ""
echo "  ✅ 服务已更新"
echo "  🌐 访问地址: http://${public_ip}:8000"
echo "  📋 查看日志: docker compose logs -f backend"
echo "  🔖 当前版本: ${GIT_SHA}"
echo ""
