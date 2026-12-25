"""Container health / readiness probe (ops P1-13).

Exports :func:`readiness_check`, a single, side-effect-free function that
each container concern can be checked through:

* **db**        — a ``SELECT 1`` round-trip on the shared engine
* **redis**     — a ``PING`` on the cached client
* **scheduler** — the cross-worker heartbeat written by the leader worker
* **data**      — freshness of the most recent daily bar

The result is a JSON-safe dict with an overall ``status`` and a
per-component breakdown so that ECS / load balancers / on-call engineers
can see *which* dependency is degraded without SSH-ing in to read logs.

Design contract:

* **Never raises.** Every probe is individually guarded; a probe failure
  becomes ``{"status": "error", ...}`` for that component, never an
  exception out of :func:`readiness_check`.
* **Degraded ≠ dead.** ``db`` and ``redis`` are *critical* (they flip the
  overall status to ``degraded``). Stale data and a missing scheduler
  heartbeat are *warnings* — surfaced but non-fatal — because a fresh
  deploy or a weekend can legitimately produce stale bars.
* **Never blocks the response.** Probes run concurrently with a hard
  overall deadline. A slow DB query or a stuck scheduler call cannot make
  the whole ``/health`` endpoint time out (see ops incident 2026-07-16).
* **Cheap under pressure.** Health checks use dedicated short-lived DB
  connections in autocommit mode and set a short ``statement_timeout`` so
  they do not compete with the main ORM connection pool for long-running
  queries.
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.config import get_settings

# A market bucket is "stale" once its latest daily bar is older than this
# many calendar days. 4 days tolerates a normal Fri→Mon weekend gap plus a
# public holiday without crying wolf.
_STALE_AFTER_DAYS = 4

# Health checks must never compete with the main application connection pool.
# Use a dedicated NullPool engine so every probe opens and immediately closes
# its own short-lived connection, and set a hard statement_timeout so a slow
# query can never pin a probe thread (ops incident 2026-07-16).
_HEALTH_STATEMENT_TIMEOUT_MS = 3000
_health_engine = create_engine(
    get_settings().database_url,
    poolclass=NullPool,
    pool_pre_ping=True,
    connect_args={
        "connect_timeout": 5,
        "options": f"-c statement_timeout={_HEALTH_STATEMENT_TIMEOUT_MS}",
    },
)

# Overall /health response must return faster than this. Load balancers and
# ECS probes typically use 5–10s; we keep a 4s ceiling so there is headroom.
_HEALTH_TIMEOUT_SECONDS = 4.0

# Short-lived cache so a burst of health probes during deploy does not
# hammer DB/Redis. 5s is enough to let nginx/backend startup probes share
# one result without making the check feel stale.
_CACHE_TTL_SECONDS = 5.0

# Reusable thread pool for concurrent probes. Thread-safe; created lazily.
_executor: ThreadPoolExecutor | None = None
_executor_lock = threading.Lock()

_cache: dict[str, Any] = {}
_cache_lock = threading.Lock()


def _get_executor() -> ThreadPoolExecutor:
    """Return the shared probe executor, creating it lazily."""
    global _executor  # noqa: PLW0603
    if _executor is None:
        with _executor_lock:
            if _executor is None:
                # 4 probes in parallel; max_workers=4 is plenty.
                _executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="health-")
    return _executor


def _classify_exception(exc: Exception) -> dict[str, Any]:
    """Return a structured error dict that distinguishes pool exhaustion."""
    from sqlalchemy.exc import OperationalError
    from sqlalchemy.exc import TimeoutError as SATimeoutError

    detail = exc.__class__.__name__
    if isinstance(exc, SATimeoutError):
        detail = "QueuePoolTimeout"
    elif isinstance(exc, OperationalError):
        # psycopg2 OperationalError message usually contains the real cause.
        msg = str(exc).lower()
        if "connection" in msg and ("refused" in msg or "closed" in msg):
            detail = "DBConnectionError"
        elif "too many clients" in msg:
            detail = "DBTooManyClients"
    return {"status": "error", "detail": detail}


def _check_db() -> dict[str, Any]:
    """Round-trip ``SELECT 1`` using a dedicated, non-pooled connection.

    The connection comes from a private NullPool engine so a saturated main
    QueuePool cannot make this probe time out. ``statement_timeout`` is set
    once at connection level via ``connect_args`` and is therefore guaranteed
    to apply to the probe query.
    """
    try:
        with _health_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok"}
    except FutureTimeoutError:
        return {"status": "error", "detail": "probe_timeout"}
    except Exception as exc:  # noqa: BLE001
        return _classify_exception(exc)


def _check_redis() -> dict[str, Any]:
    """PING the configured Redis instance."""
    try:
        from app.core.redis_client import get_redis_client

        if get_redis_client().ping():
            return {"status": "ok"}
        return {"status": "error", "detail": "ping returned falsy"}
    except FutureTimeoutError:
        return {"status": "error", "detail": "probe_timeout"}
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "detail": exc.__class__.__name__}


def _check_scheduler() -> dict[str, Any]:
    """Report scheduler liveness via the cross-worker Redis heartbeat."""
    try:
        from app.core.scheduler import is_scheduler_running

        running = is_scheduler_running()
        # A missing heartbeat is a warning, not a hard failure — the API
        # worker is not necessarily the scheduler leader.
        return {"status": "ok" if running else "warn", "running": running}
    except FutureTimeoutError:
        return {"status": "warn", "detail": "probe_timeout"}
    except Exception as exc:  # noqa: BLE001
        return {"status": "warn", "detail": exc.__class__.__name__}


def _check_llm_keys() -> dict[str, Any]:
    """Probe whether LLM provider keys are configured.

    2026-07-24 add: 调研发现生产 .env 三 secret 全空（DeepSeek/MiniMax/雪球/Tushare），
    但 LLM 调用没告警通道。接入 /health probe 后：
      - frontend 可看到"LLM 不可用"
      - on-call 通过 /health 监控告警
      - secret rotate 不再是静默缺口
    非关键 probe：空 key 是 warn，不让 /health 整体 degraded（避免 page）。
    """
    try:
        from app.services.llm import check_llm_health

        info = check_llm_health()
        minimax_ok = bool(info.get("minimax_available"))
        deepseek_ok = bool(info.get("deepseek_available"))
        # 2026-09-29 主次 LLM 切换链：透传链状态，方便排障时一眼看到
        # 谁在干活、谁在冷却。minimax/deepseek_configured 保留向后兼容
        # （前端目前未消费这些字段，但外部监控可能依赖）。
        chain_fields = {
            "chain_order": info.get("chain_order", []),
            "active_chain": info.get("active_chain", []),
            "cooling_down": info.get("cooling_down", []),
            "last_used_provider": info.get("last_used_provider"),
        }
        if info.get("personal_trial"):
            return {
                **chain_fields,
                "status": "ok" if minimax_ok else "warn",
                "detail": "personal_trial_configured" if minimax_ok else "personal_trial_unavailable",
                "minimax_configured": minimax_ok,
                "deepseek_configured": deepseek_ok,
                "active_chain": ["minimax"] if minimax_ok else [],
            }
        active = set(chain_fields["active_chain"])
        usable = active.difference(chain_fields["cooling_down"])
        return {
            "status": "ok" if usable else "warn",
            "detail": "configured" if usable else (
                "all_providers_cooling_down" if active else "no_llm_keys_configured"
            ),
            "minimax_configured": minimax_ok,
            "deepseek_configured": deepseek_ok,
            **chain_fields,
        }
    except FutureTimeoutError:
        return {"status": "warn", "detail": "probe_timeout"}
    except Exception as exc:  # noqa: BLE001
        return {"status": "warn", "detail": exc.__class__.__name__}


def _check_data_staleness() -> dict[str, Any]:
    """Probe the composite primary key once per active symbol, never join all bars."""
    try:
        with _health_engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT COALESCE(i.market, 'unknown'), max(b.trade_date)
                FROM etf_info i
                LEFT JOIN LATERAL (
                    SELECT trade_date FROM instrument_daily_bar
                    WHERE etf_code = i.code ORDER BY trade_date DESC LIMIT 1
                ) b ON true
                WHERE i.status = 'active'
                GROUP BY 1
            """)).all()
    except FutureTimeoutError:
        return {"status": "warn", "detail": "probe_timeout"}
    except Exception as exc:  # noqa: BLE001
        return {"status": "warn", "detail": exc.__class__.__name__}

    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()

    def describe(latest: date | None) -> dict[str, Any]:
        if isinstance(latest, datetime):
            latest = latest.date()
        age = (today - latest).days if latest else None
        return {
            "status": "ok" if age is not None and 0 <= age <= _STALE_AFTER_DAYS else "warn",
            "age_days": age,
            "latest_date": latest.isoformat() if latest else None,
        }

    markets = {name: describe(value) for name, value in rows}
    stale = sorted(name for name, data in markets.items() if data["status"] != "ok")
    if not rows:
        stale = ["all"]
    markets["overall"] = describe(max((value for _, value in rows if value), default=None))
    return {"status": "warn" if stale else "ok", "stale_markets": stale, "markets": markets}


def _run_probes() -> dict[str, Any]:
    """Run all five probes concurrently and return their results."""
    executor = _get_executor()
    probes = {
        "db": _check_db,
        "redis": _check_redis,
        "scheduler": _check_scheduler,
        "data": _check_data_staleness,
        "llm": _check_llm_keys,
    }
    futures = {name: executor.submit(fn) for name, fn in probes.items()}
    components: dict[str, Any] = {}
    for name, future in futures.items():
        try:
            components[name] = future.result(timeout=_HEALTH_TIMEOUT_SECONDS)
        except FutureTimeoutError:
            components[name] = {"status": "error" if name in ("db", "redis") else "warn", "detail": "probe_timeout"}
    return components


def _pool_status() -> dict[str, int]:
    """Return SQLAlchemy connection pool counters for observability."""
    try:
        from app.core.database import engine

        pool = engine.pool
        return {
            "size": pool.size(),
            "checked_in": pool.checked_in(),
            "checked_out": pool.checked_out(),
            "overflow": pool.overflow(),
        }
    except Exception:  # noqa: BLE001
        return {"size": -1, "checked_in": -1, "checked_out": -1, "overflow": -1}


def readiness_check() -> dict[str, Any]:
    """Probe every container concern and return a JSON-safe health report.

    The check is cached for ``_CACHE_TTL_SECONDS`` so a burst of deploy
    probes / load balancer checks does not overload DB/Redis.
    """
    with _cache_lock:
        cached = _cache.get("report")
        cached_at = _cache.get("cached_at", 0.0)
        if cached and (time.time() - cached_at) < _CACHE_TTL_SECONDS:
            return cached

    from app.core.calendar import calendar_health

    components = _run_probes()
    components["calendar"] = calendar_health()

    critical_ok = all(
        components[name]["status"] == "ok" for name in ("db", "redis")
    )

    report = {
        "status": "ok" if critical_ok else "degraded",
        "ready": critical_ok,
        "version": __import__("app.main", fromlist=["__version__"]).__version__,
        "git_sha": __import__("app.main", fromlist=["GIT_SHA"]).GIT_SHA,
        "checked_at": datetime.now(UTC).isoformat(),
        "pool": _pool_status(),
        "components": components,
    }

    with _cache_lock:
        _cache["report"] = report
        _cache["cached_at"] = time.time()

    return report


def _warm_cache() -> None:
    """Best-effort background warm-up of the health cache at startup."""
    try:
        readiness_check()
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).debug("Health cache warm-up failed: %s", exc)


# Warm the cache in a background thread when this module is first imported,
# so the very first HTTP /health request is served from cache.
threading.Thread(target=_warm_cache, daemon=True, name="health-warmup").start()
