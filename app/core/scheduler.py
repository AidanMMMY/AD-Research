"""APScheduler background task scheduler.

Provides scheduled execution of daily ETL, indicator calculation,
scoring, report generation, market scan, and signal generation jobs.
"""

import json
import logging
from datetime import UTC, date, datetime, time, timedelta
from functools import partial
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.core import indicator_reservation
from app.core.database import SessionLocal
from app.core.etl_log_helper import record_etl
from app.core.paper_progress import PaperRunProgress
from app.core.paper_trade_lease import PaperBudgetExpired, PaperLeaseLost, paper_trade_lease
from app.core.redis_client import get_redis_client, redis_lock
from app.core.scheduler_activity import activity
from app.data.pipelines.a_share import AShareETLPipeline
from app.data.pipelines.a_share_stock_daily import AStockDailyPipeline
from app.data.pipelines.a_share_stock_discovery import AShareStockDiscoveryPipeline
from app.data.pipelines.a_share_stock_financials import AStockFinancialsPipeline
from app.data.pipelines.a_share_stock_fundamental import AStockFundamentalPipeline
from app.data.pipelines.crypto_daily import CryptoDailyPipeline
from app.data.pipelines.etf_holdings import ETFHoldingsPipeline
from app.data.pipelines.etf_metadata_enrichment import ETFMetadataEnrichmentPipeline
from app.data.pipelines.fund_flow import FundFlowPipeline
from app.data.pipelines.futures import FuturesContractDiscoveryPipeline, FuturesDailyPipeline
from app.data.pipelines.listing_events import ListingEventsPipeline
from app.data.pipelines.market_fund_flow import MarketFundFlowPipeline
from app.data.pipelines.microstructure import MicrostructurePipeline
from app.data.pipelines.research_reports import ResearchReportsPipeline
from app.data.pipelines.search_trends import SearchTrendsPipeline
from app.data.pipelines.sec_edgar import SecEdgarPipeline
from app.data.pipelines.us_backfill import USHistoricalBackfillPipeline
from app.data.pipelines.us_etf import USDailyPipeline
from app.data.pipelines.us_etf_discovery import USEtfDiscoveryPipeline
from app.data.pipelines.us_stock_discovery import USStockDiscoveryPipeline
from app.data.pipelines.us_stock_enrichment import USStockEnrichmentPipeline
from app.models.etf import ETFInfo
from app.models.etl import ETLLog, StrategyConfig
from app.models.pool import ETFPools
from app.scripts.backfill_a_share_adj_factor import backfill_adj_factor
from app.services.etf_scanner_service import ETFScannerService
from app.services.report_service import ReportService
from app.services.scoring_service import ScoringService
from app.services.signal_service import SignalService
from app.strategies.base import StrategyRegistry
from app.tasks.indicator import INDICATOR_MIN_COVERAGE, calculate_indicators, indicator_done_key

# Limit the default APScheduler thread pool. The default 20 workers can
# launch too many long-running DB-holding jobs concurrently and exhaust the
# backend connection pool (Action-253 follow-up). 5 concurrent scheduler
# jobs is enough for our nightly batch while leaving headroom for the API.
#
# ``job_defaults`` (2026-07-27, P0): APScheduler 3.x defaults
# ``misfire_grace_time`` to **1 second**. With ~45 interval jobs aligned
# on the same second (every 5/10-minute boundary), the scheduler thread
# processes due jobs in registration order and any job reached >1s late
# was silently DROPPED — ``news_translate_10m``, ``news_full_content_10m``,
# sentiment batch, event categorization and a dozen RSS sources had
# literally never run a single tick (0 rows in etl_log). 300s grace lets
# a crowded tick run late instead of never; ``coalesce`` collapses the
# backlog to one run per job. See
# docs/dev-notes/20260727-news-source-expansion.md for the full autopsy.
# 2026-07-28 (health-audit follow-up): 5 workers + 107 hourly jobs all
# firing on the same second starved the pool — LLM marketing-filter /
# jina fetches held slots past the 300s misfire grace, so 16 hourly
# jobs were silently coalesce-discarded for ~5h (audit:
# docs/dev-notes/20260728-source-health-audit.md). Fixes applied:
#   * max_workers 5 -> 10 (still bounded vs the DB connection pool;
#     the Action-253 concern above stands, just rebalanced for the
#     652-source fleet)
#   * jitter=600 on every hourly trigger below, spreading each wave
#     across a 10-minute window instead of one second
scheduler = BackgroundScheduler(
    executors={"default": ThreadPoolExecutor(max_workers=10)},
    job_defaults={"misfire_grace_time": 300, "coalesce": True},
)

# Names for distributed locks used by scheduled jobs.
_LOCK_ETL = "daily_etl"
_LOCK_DAILY_PIPELINE = "daily_pipeline"

# Running ETL jobs older than this are considered stuck and will be cleaned
# up before the next scheduled run (see ``cleanup_stuck_etl_jobs``).
# This is the **default** for jobs without a dedicated entry in
# ``_ETL_JOB_MAX_RUNTIME_MINUTES`` below.
_STUCK_ETL_THRESHOLD_MINUTES = 120

# 2026-10-25（P1-1，docs/dev-notes/20261025-backend-health-survey.md）：
# 一刀切的 120 分钟阈值会误杀合法长任务——每小时 :45 的
# ``cleanup_stuck_etl_jobs`` 把仍在跑的 ETLLog 标 failed 并删掉仍被合法
# 持有的 Redis 锁（最典型：信号生成锁 TTL 公式可到 4h，锁被提前删掉后
# ``paper_trade_auto`` 09:30 起可与仍在运行的信号生成并发执行）。清理
# 阈值是护栏不是闹钟，必须 ≥ 每个 job 的最长合法运行，且按 job 分级：
#   * indicator_calculation / us_* / crypto_* / indicator_calc（泛型名）：
#     Celery 指标任务硬限 6h（``app/tasks/indicator.py`` time_limit）。
#   * signal_generation：daily_pipeline 锁 TTL = max(1800, min(14400, ...))
#     → 最长 4h（见 ``run_signal_generation``）。
#   * a_share_adj_factor_backfill：redis_lock expire_seconds=14400 → 4h。
#   * 其余 job（日线 ETL / 发现 / 财报等）维持默认 2h。
_ETL_JOB_MAX_RUNTIME_MINUTES: dict[str, int] = {
    "indicator_calculation": 360,
    "us_indicator_calculation": 360,
    "crypto_indicator_calculation": 360,
    "indicator_calc": 360,
    "signal_generation": 240,
    "a_share_adj_factor_backfill": 240,
    # 2026-11-15：fund_flow_daily 正常 1-2 分钟跑完；幽灵挂死行要等
    # 默认 120min 阈值才被清（生产实测多次 135min failed 残行）。30min
    # 足够宽裕，让幽灵行快速出局不挡后续调度。
    "fund_flow_daily": 30,
    "market_fund_flow_daily": 15,
    # 2026-12-05：digest 六章节在 GLM 免费档速率下需要 2h+，默认 120min
    # 阈值把它当卡死清掉 → content_md 永远为 NULL（生产日志实证 136min 被杀）。
    # 240min 给慢速 LLM 留足全程；回主 MiniMax 后可再收紧。
    "daily_digest": 240,
}


def _stuck_threshold_for(job_name: str | None, default: int) -> int:
    """Return the per-job stuck threshold in minutes (default 2h)."""
    if not job_name:
        return default
    return _ETL_JOB_MAX_RUNTIME_MINUTES.get(job_name, default)


# 2026-07-19：磁盘监控阈值（/data 实际容量 118GB / resize2fs 后）。
# 2026-07-17 /data 100% 触发 Redis 写失败 / health degraded（见 20260717-disk-full
# runbook），但当时 /data 仅 40GB，现在已扩到 120GB。阈值按新容量重配：
#   - 80% warn  → 96GB  → 提醒人工清理
#   - 95% error → 114GB → 强烈建议立刻清理，否则会撞 2026-07-17 同样的故障
# 旧 memory 里"40GB / 80% 阈值"已过期，这里以新容量为基准。
_DISK_WARN_RATIO = 0.80
_DISK_ERROR_RATIO = 0.95
_DISK_PATHS = ("/data", "/")


# Maps ETLLog.job_name -> Redis lock name(s) used by the scheduler.
# Keep this in sync with the lock names used in each run_* function below.
_ETL_JOB_LOCK_MAP: dict[str, str | list[str]] = {
    "a_share_daily_etl": "daily_pipeline",
    "a_stock_daily_etl": "a_stock_daily_pipeline",
    "a_share_fundamental_etl": "a_stock_fundamental_pipeline",
    "a_share_discovery_etl": "a_stock_discovery",
    "a_share_financials_etl": "a_stock_financials",
    "a_share_adj_factor_backfill": "a_share_adj_factor_backfill",
    "us_daily_etl": "us_daily_pipeline",
    "us_historical_backfill": "us_backfill_pipeline",
    "us_etf_discovery": "us_etf_discovery",
    "us_stock_discovery": "us_stock_discovery",
    "us_stock_enrichment": "us_stock_enrichment",
    "atlas_cn_business": "atlas_cn_business",
    "atlas_depth_review": "atlas_depth_review",
    "crypto_daily_etl": "crypto_daily_pipeline",
    "weekly_pool_reports": "weekly_pool_reports",
    "research_notebooks": "research_notebooks",
    "weekly_opportunity_radar": "weekly_opportunity_radar",
    "monthly_opportunity_radar": "monthly_opportunity_radar",
    "quarterly_opportunity_radar": "quarterly_opportunity_radar",
    "sw_industry_index_refresh": "sw_industry_index_refresh",
    "etf_scan": "etf_scan",
    "etf_metadata_enrichment": "etf_metadata_enrichment",
    "etf_holdings": "etf_holdings",
    "listing_events_daily": "listing_events_daily",
    "futures_contracts_refresh": "futures_contracts_refresh",
    "futures_daily": "futures_daily",
    "sec_edgar_daily": "sec_edgar_daily",
    "microstructure_daily": "microstructure_daily",
    "fund_flow_daily": "fund_flow_daily",
    "market_fund_flow_daily": "market_fund_flow_daily",
    "research_reports_daily": "research_reports_daily",
    "search_trends_daily": "search_trends_daily",
    "china_macro_daily": "china_macro_daily",
    "global_indices_daily": "global_indices_daily",
    "cninfo_reports_daily": "cninfo_reports_daily",
    "daily_digest": "daily_digest",
    # score / signal 与 A 股日线共用 daily_pipeline 锁（见 run_* 内注释：
    # 信号生成要等日线 pipeline 完成，paper_trade_auto 再等信号生成），
    # 因此锁名都映射到 daily_pipeline——stuck 清理时按 ETLLog.job_name
    # 反查这里定位 Redis 锁。
    "score_calculation": "daily_pipeline",
    "signal_generation": "daily_pipeline",
}


def _resolve_a_share_target_date(
    target_date: date | None,
    db: Any,
) -> date | None:
    """解析显式 target_date，未传入时从 A 股最新 bar 推断。

    查询 ``instrument_daily_bar`` 表中 ``market='A股'`` 的最大
    ``trade_date``，避免调度器在 bars 未落地时发起空跑任务。

    当最新 bar 明显滞后（>2 个交易日）时打印告警，便于运维在数据
    停滞时第一时间发现，而不是等到下游指标/评分缺失才排查。
    """
    if target_date is not None:
        return target_date

    from app.models.etf import ETFInfo, InstrumentDailyBar

    row = (
        db.query(InstrumentDailyBar.trade_date)
        .join(ETFInfo, ETFInfo.code == InstrumentDailyBar.etf_code)
        .filter(ETFInfo.market == "A股")
        .order_by(InstrumentDailyBar.trade_date.desc())
        .first()
    )
    latest = row[0] if row else None
    if latest is not None:
        today = date.today()
        lag = (today - latest).days
        # 简单 heuristic：非周五时滞后 >2 个自然日即告警
        if lag > 2:
            logger = logging.getLogger(__name__)
            logger.warning(
                "A-share latest bar %s is %d calendar day(s) behind today %s; "
                "indicator calc may operate on stale data",
                latest,
                lag,
                today,
            )
    return latest


def _acquire_indicator_date_lock(target_date: date, full_history: bool) -> str | None:
    """Return this dispatch's owner ID or None if either history mode is busy."""
    return indicator_reservation.reserve(
        get_redis_client(), target_date, full_history, indicator_done_key("A股", target_date)
    )


def _dispatch_a_share_indicators(day: date, full_history: bool) -> bool:
    owner = _acquire_indicator_date_lock(day, full_history)
    if not owner:
        return False
    try:
        calculate_indicators.delay(
            target_date=day.isoformat(),
            full_history=full_history,
            market_filter="A股",
            reservation=owner,
        )
    except Exception:
        # Only discard our own reservation. A delayed broker delivery may
        # still arrive, so the worker also checks ownership before starting.
        indicator_reservation.finish(
            get_redis_client(),
            day,
            full_history,
            owner,
            indicator_done_key("A股", day),
            json.dumps(
                {"status": "dispatch_failed", "market": "A股", "target_date": day.isoformat()}
            ),
            indicator_reservation.RESERVATION_SECONDS,
        )
        raise
    return True


def _lock_names_for_job(job_name: str) -> list[str]:
    """Return Redis lock name(s) that may belong to a given ETL job."""
    mapped = _ETL_JOB_LOCK_MAP.get(job_name)
    names: list[str] = []
    if mapped:
        if isinstance(mapped, list):
            names.extend(mapped)
        else:
            names.append(mapped)
    if job_name not in names:
        names.append(job_name)
    return names


def cleanup_stuck_etl_jobs(threshold_minutes: int = _STUCK_ETL_THRESHOLD_MINUTES) -> int:
    """Clean up ETL jobs stuck in the ``running`` state.

    When a container is SIGKILLed or a process dies without updating its
    ``ETLLog`` row, the record stays ``running`` and the Redis lock may still
    be held.  Only mark stale rows failed. Redis leases expire automatically;
    a historical log cannot prove ownership of the current lease.

    ``threshold_minutes`` is the **default** max runtime; jobs listed in
    ``_ETL_JOB_MAX_RUNTIME_MINUTES`` use their own (longer) threshold so a
    legitimate multi-hour run (signal generation up to 4h, indicator Celery
    task up to 6h, adj_factor backfill 4h) is never reaped mid-flight
    (P1-1, see the comment block above that dict).

    Returns the number of stuck rows cleaned up.
    """
    # 预筛窗口取所有阈值的最小值：保证不会漏掉任何可能该清理的行，
    # 再在逐行判断时用该 job 自己的阈值放行仍在合法运行时长内的行。
    min_threshold = min([threshold_minutes, *_ETL_JOB_MAX_RUNTIME_MINUTES.values()])
    cutoff = datetime.now(UTC) - timedelta(minutes=min_threshold)
    now = datetime.now(UTC)
    cleaned = 0

    with SessionLocal() as db:
        stuck_logs = (
            db.query(ETLLog)
            .filter(ETLLog.status == "running")
            .filter(ETLLog.start_time < cutoff)
            .order_by(ETLLog.start_time.asc())
            .with_for_update(skip_locked=True)
            .all()
        )

        if not stuck_logs:
            return 0

        logger = logging.getLogger(__name__)
        logger.warning(
            "Found %d running ETL job(s) older than %d minutes (min threshold); "
            "applying per-job thresholds",
            len(stuck_logs),
            min_threshold,
        )

        for log in stuck_logs:
            job_name = log.job_name or "unknown"
            threshold = _stuck_threshold_for(job_name, threshold_minutes)
            # SQLite 返回 naive datetime（DateTime(timezone=True) 不生效），
            # 统一补 UTC 再做差。
            started = log.start_time
            if started is not None and started.tzinfo is None:
                started = started.replace(tzinfo=UTC)
            age_minutes = (now - started).total_seconds() / 60 if started is not None else None
            # 仍在该 job 合法运行时长内（如跑了 3h 的信号生成）——放行，
            # 只记 info，绝不标 failed / 删活锁。
            if age_minutes is not None and age_minutes < threshold:
                logger.info(
                    "ETL job %s has been running %.0f min (< its %d min "
                    "threshold); leaving it alone",
                    job_name,
                    age_minutes,
                    threshold,
                )
                continue

            start = log.start_time.isoformat() if log.start_time else "?"
            logger.warning(
                "Cleaning up stuck ETL job %s (started %s, age %.0f min >= " "threshold %d min)",
                job_name,
                start,
                age_minutes or -1,
                threshold,
            )

            log.status = "failed"
            log.end_time = now
            log.error_msg = (
                log.error_msg or ""
            ) + "; [scheduler-cleanup] process terminated or lease expired"
            cleaned += 1

        try:
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("Failed to commit stuck-ETL cleanup")
            raise

    return cleaned


# ── Scheduler loop-failure observability (P1-3, 2026-10-25) ──────────────────
#
# 背景：docs/dev-notes/20261025-backend-health-survey.md P1-3——
# ``run_paper_trade_auto`` 等调度循环里的 ``except Exception: continue``
# 零日志零计数，任何失败（行情超时、配额、下架币）完全不可观测。
# 统一走本助手：warning 日志（含异常与标的/账户上下文）+ 带日期的 Redis
# 失败计数器（key 按日滚动、TTL 7 天防膨胀，供 watchdog / 告警按日聚合）。
_SCHEDULER_LOOP_FAILURE_PREFIX = "ad:scheduler:loop_failure"
_SCHEDULER_LOOP_FAILURE_TTL_SECONDS = 7 * 24 * 3600


def _record_loop_failure(job_name: str, context: str, exc: BaseException | None = None) -> None:
    """Log a swallowed per-item scheduler-loop failure and bump a dated counter.

    Args:
        job_name: 调度 job 名（如 ``paper_trade_auto``），用作日志与计数器维度。
        context: 失败项的上下文（如 ``account_error:TimeoutError`` / ``etf:510300.SH``）。
        exc: 捕获到的异常（None 时仅记 warning 文案）。
    """
    logger = logging.getLogger(__name__)
    logger.warning("[scheduler-loop] %s item failed: %s", job_name, context, exc_info=exc)
    try:
        client = get_redis_client()
        key = f"{_SCHEDULER_LOOP_FAILURE_PREFIX}:{job_name}:{date.today().isoformat()}"
        pipe = client.pipeline()
        pipe.incr(key)
        pipe.expire(key, _SCHEDULER_LOOP_FAILURE_TTL_SECONDS)
        pipe.execute()
    except Exception:
        # 计数器失败不能影响主流程；warning 日志已经留下了痕迹。
        logger.exception(
            "[scheduler-loop] failed to bump failure counter for %s (%s)",
            job_name,
            context,
        )


def check_disk_usage() -> dict[str, dict[str, float]]:
    """检查 /data 与 / 的磁盘使用率，超阈值打 warning/error 日志。

    2026-07-17 /data 100% 触发 Redis 写失败 + /health degraded (见
    20260717-disk-full-redis-write-error.md)；当时 /data 仅 40GB，
    现已 resize2fs 到 118GB。本函数作为低成本兜底：每小时由 scheduler
    触发，超阈值打日志（warn = 80%, error = 95%），便于运维提前干预。
    没接 Prometheus / Grafana — 项目目前没有集中监控；日志路径走
    docker compose logs backend 即可检索。

    Returns:
        每路径一个 dict: ``{path: {"total_gb", "used_gb", "free_gb", "ratio"}}``，
        便于后续接 API 暴露或写 JSON 指标文件。
    """
    import shutil

    logger = logging.getLogger(__name__)
    out: dict[str, dict[str, float]] = {}
    for path in _DISK_PATHS:
        if not Path(path).exists():
            continue
        try:
            usage = shutil.disk_usage(path)
        except Exception:
            logger.exception("disk_usage check failed for %s", path)
            continue
        total_gb = usage.total / (1024**3)
        used_gb = usage.used / (1024**3)
        free_gb = usage.free / (1024**3)
        ratio = usage.used / usage.total if usage.total else 0.0
        out[path] = {
            "total_gb": round(total_gb, 2),
            "used_gb": round(used_gb, 2),
            "free_gb": round(free_gb, 2),
            "ratio": round(ratio, 4),
        }
        if ratio >= _DISK_ERROR_RATIO:
            logger.error(
                "[disk] %s 已用 %.1f%% (%.1f/%.1f GB)，超过 error 阈值 %.0f%%，"
                "请立即清理（参考 docs/dev-notes/20260717-disk-full-redis-write-error.md）",
                path,
                ratio * 100,
                used_gb,
                total_gb,
                _DISK_ERROR_RATIO * 100,
            )
        elif ratio >= _DISK_WARN_RATIO:
            logger.warning(
                "[disk] %s 已用 %.1f%% (%.1f/%.1f GB)，超过 warn 阈值 %.0f%%，" "建议尽快清理",
                path,
                ratio * 100,
                used_gb,
                total_gb,
                _DISK_WARN_RATIO * 100,
            )
        else:
            logger.debug(
                "[disk] %s 已用 %.1f%% (%.1f/%.1f GB)", path, ratio * 100, used_gb, total_gb
            )
    return out


def _latest_a_share_close(now: datetime | None = None) -> date:
    """Use the latest closed Shanghai session, including today's post-close run."""
    from app.core.calendar import last_n_trading_days

    now = now or datetime.now(ZoneInfo("Asia/Shanghai"))
    anchor = now.date() if now.hour >= 15 else now.date() - timedelta(days=1)
    return last_n_trading_days(1, anchor)[0]


def run_close_reconciliation():
    """Retry a missing/partial close before the evening indicator pass."""
    from sqlalchemy import func

    from app.models.etf import InstrumentDailyBar

    day = _latest_a_share_close()
    with SessionLocal() as db:
        by_kind = dict(
            db.query(ETFInfo.instrument_type, func.count())
            .join(InstrumentDailyBar, ETFInfo.code == InstrumentDailyBar.etf_code)
            .filter(ETFInfo.market == "A股", ETFInfo.status == "active", InstrumentDailyBar.trade_date == day)
            .group_by(ETFInfo.instrument_type)
            .all()
        )
        active = dict(
            db.query(ETFInfo.instrument_type, func.count())
            .filter(ETFInfo.market == "A股", ETFInfo.status == "active")
            .group_by(ETFInfo.instrument_type)
            .all()
        )
    for kind, job in (("ETF", run_a_share_etl), ("STOCK", run_a_share_stock_etl)):
        if by_kind.get(kind, 0) < active.get(kind, 0) * INDICATOR_MIN_COVERAGE:
            if kind == "ETF":
                from app.data.pipelines.etf_close import ETFClosingRepair

                try:
                    with redis_lock(
                        _LOCK_DAILY_PIPELINE, expire_seconds=3600, wait_timeout=300
                    ) as acquired:
                        if acquired:
                            with SessionLocal() as db:
                                result = ETFClosingRepair(db, day).run()
                                if (
                                    by_kind.get(kind, 0) + result.records
                                    >= active[kind] * INDICATOR_MIN_COVERAGE
                                ):
                                    continue
                except Exception as exc:
                    logging.getLogger(__name__).warning(
                        "ETF repair unavailable (%s)", type(exc).__name__
                    )
            job(target_date=day)


def run_a_share_etl(target_date: date | None = None, prefer_sina: bool = False):
    """Run the A-share ETF daily ETL pipeline.

    Args:
        target_date: If provided, fetch bars for this date instead of the latest close.
            Useful for backfilling missed runs.
        prefer_sina: If True, prefer Sina data source over East Money (more
            stable for bulk backfills).
    """
    target_date = target_date or _latest_a_share_close()
    with redis_lock(_LOCK_DAILY_PIPELINE, expire_seconds=3600) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] A-share ETL skipped: daily pipeline lock in use")
            return

        with SessionLocal() as db:
            pipeline = AShareETLPipeline(db, target_date=target_date, prefer_sina=prefer_sina)
            result = pipeline.run_with_retry(max_attempts=3)
            print(
                f"[Scheduler] A-share ETL (target={target_date}, sina={prefer_sina}): success={result.success}, records={result.records}"
            )


def run_a_share_stock_etl(target_date: date | None = None):
    """Run the A-share individual stock daily ETL pipeline.

    Fetches daily OHLCV bars for all active A-share individual stocks
    using Tushare as the data source.

    Scheduled at 16:00 Beijing time (1 hour after A-share market close).

    Args:
        target_date: If provided, fetch bars for this date instead of the latest close.
    """
    target_date = target_date or _latest_a_share_close()
    with redis_lock("a_stock_daily_pipeline", expire_seconds=7200) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] A-stock daily ETL skipped: lock in use")
            return

        with SessionLocal() as db:
            pipeline = AStockDailyPipeline(db, target_date=target_date)
            result = pipeline.run_with_retry(max_attempts=3)
            print(
                f"[Scheduler] A-stock daily ETL (target={target_date}): "
                f"success={result.success}, records={result.records}"
            )


def run_a_share_stock_fundamental(target_date: date | None = None):
    """Run the A-share individual stock fundamental/valuation ETL pipeline.

    Fetches daily_basic (PE, PB, market cap, turnover) from Tushare
    for all A-share stocks. Uses the market-wide endpoint for efficiency.

    Scheduled at 16:30 daily (after the daily bar ETL completes).

    Args:
        target_date: If provided, fetch fundamentals for this date instead of yesterday.
    """
    with redis_lock("a_stock_fundamental_pipeline", expire_seconds=3600) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] A-stock fundamental ETL skipped: lock in use")
            return

        with SessionLocal() as db:
            pipeline = AStockFundamentalPipeline(db, target_date=target_date)
            result = pipeline.run_with_retry(max_attempts=2)
            print(
                f"[Scheduler] A-stock fundamental ETL (target={target_date}): "
                f"success={result.success}, records={result.records}"
            )


@record_etl("atlas_cn_business", source="tushare")
def run_atlas_cn_business():
    from app.services.atlas_profiles import refresh

    with redis_lock("atlas_cn_business", expire_seconds=600) as acquired:
        if not acquired:
            return {"skipped": True, "skip_reason": "collector_busy"}
        return refresh()


@record_etl("atlas_depth_review", source="cninfo_local")
def run_atlas_depth_review():
    from app.services.atlas_depth_jobs import refresh

    with redis_lock("atlas_depth_review", expire_seconds=600) as acquired:
        if not acquired:
            return {"skipped": True, "skip_reason": "collector_busy"}
        return refresh()


def run_a_share_stock_discovery():
    """Run the A-share individual stock discovery pipeline (weekly Monday 01:00).

    Fetches the full A-share stock list from Tushare stock_basic across
    SSE, SZSE, and BSE, and upserts into etf_info.
    """
    with redis_lock("a_stock_discovery", expire_seconds=7200) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] A-share stock discovery skipped: lock in use")
            return
        with SessionLocal() as db:
            pipeline = AShareStockDiscoveryPipeline(db)
            result = pipeline.run_with_retry(max_attempts=2)
            print(
                f"[Scheduler] A-share stock discovery: "
                f"success={result.success}, records={result.records}"
            )


def run_a_share_stock_financials():
    """Run the A-share individual stock financial statements pipeline (weekly Monday 02:00).

    Fetches quarterly income statements and balance sheets from Tushare
    income_vip and balancesheet_vip endpoints. Processes a rotating batch
    of ~50 stocks per run to stay within rate limits.
    """
    with redis_lock("a_stock_financials", expire_seconds=7200) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] A-share stock financials skipped: lock in use")
            return
        with SessionLocal() as db:
            pipeline = AStockFinancialsPipeline(db)
            result = pipeline.run_with_retry(max_attempts=2)
            print(
                f"[Scheduler] A-share stock financials: "
                f"success={result.success}, records={result.records}"
            )


def run_a_share_adj_factor_backfill():
    """Weekly full-history backfill of A-share adj_factor from Tushare.

    Runs every Sunday at 03:30 Asia/Shanghai. For each active A-share
    instrument the script fetches the cumulative adjustment factor over the
    full range of locally stored daily bars, upserts the result into
    ``adj_factor_history``, and mirrors the values back to
    ``instrument_daily_bar.adj_factor`` for backwards compatibility.

    After this job completes, run ``recalc_a_share_indicators.py`` (or the
    daily 08:00/17:00 indicator calculation) to recompute A-share indicators
    on the corrected dividend-adjusted close.
    """
    lock_name = "a_share_adj_factor_backfill"
    with redis_lock(lock_name, expire_seconds=14400) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] A-share adj_factor backfill skipped: lock in use")
            return

        with SessionLocal() as db:
            result = backfill_adj_factor(
                db,
                codes=None,
                update_daily_bar=True,
                dry_run=False,
                chunk_size=5000,
            )
            print(
                f"[Scheduler] A-share adj_factor backfill: "
                f"history={result['adj_factor_history_records']}, "
                f"daily_bar_updated={result['daily_bar_updated']}, "
                f"errors={result['errors']}"
            )


def run_us_etl(target_date: date | None = None):
    """Run the US equity daily ETL pipeline.

    Fetches daily OHLCV bars for all active US instruments (ETFs + stocks)
    using FMP as primary with Tiingo fallback.

    Scheduled at 05:00 Beijing time (17:00 ET, 1 hour after US market close).

    Args:
        target_date: If provided, fetch bars for this date instead of yesterday.
    """
    with redis_lock("us_daily_pipeline", expire_seconds=3600) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] US ETL skipped: US pipeline lock in use")
            return

        with SessionLocal() as db:
            pipeline = USDailyPipeline(db, target_date=target_date)
            result = pipeline.run_with_retry(max_attempts=3)
            print(
                f"[Scheduler] US ETL (target={target_date}): "
                f"success={result.success}, records={result.records}"
            )


def run_us_historical_backfill():
    """Run a small batch of US equity historical backfill.

    Processes ~15 instruments per run, rotating through the full list of
    active US instruments. Designed to stay within Tiingo free tier limits
    (50 req/hour, 500 symbols/month) while steadily filling historical gaps.

    Scheduled every hour. Instruments that Tiingo misses are retried with
    yfinance in the same run so that multiple data sources cover the batch.
    """
    with redis_lock("us_backfill_pipeline", expire_seconds=7200) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] US historical backfill skipped: lock in use")
            return

        with SessionLocal() as db:
            pipeline = USHistoricalBackfillPipeline(db)
            result = pipeline.run_with_retry(max_attempts=2)
            print(
                f"[Scheduler] US historical backfill: "
                f"success={result.success}, records={result.records}"
            )


def run_us_indicator_calculation(target_date: date | None = None):
    """Run indicator calculation specifically for US instruments.

    Runs after the US ETL completes. Only processes US-market instruments
    to avoid redundant calculation of A-share / Crypto instruments.

    Args:
        target_date: If provided, calculate indicators up to this date.
    """
    # Wait for US pipeline lock to be released
    with redis_lock("us_daily_pipeline", expire_seconds=3600, wait_timeout=1800) as acquired:
        if not acquired:
            print(
                "⚠️ [SCHEDULER_WARN] US indicator calculation skipped: could not acquire pipeline lock"
            )
            return

        calculate_indicators.delay(
            target_date=target_date.isoformat() if target_date else None,
            full_history=False,
            market_filter="US",
        )
        print(f"[Scheduler] US indicator calculation task submitted (target={target_date})")


def run_indicator_calculation(target_date: date | None = None, full_history: bool = False):
    """Run the batch indicator calculation for A-share instruments.

    US and Crypto instruments have their own indicator calculation jobs
    (run_us_indicator_calculation, run_crypto_indicator_calculation) that
    run immediately after their respective ETL pipelines.

    The ``market_filter='A股'`` path inside ``batch_calculate_indicators``
    covers **all** active A-share instruments — both ETFs
    (``instrument_type='ETF'``) and individual stocks
    (``instrument_type='STOCK'``). It does NOT filter on ``instrument_type``,
    so a single call processes ~7 100 codes. The A-share daily-bar ETL,
    however, is split across two pipelines that fetch from different
    providers:

    * ``AShareETLPipeline`` (akshare) — only ``instrument_type == 'ETF'``
      — runs daily at 15:30 Asia/Shanghai.
    * ``AStockDailyPipeline`` (tushare) — only ``instrument_type == 'STOCK'``
      — runs daily at 16:00 Asia/Shanghai.

    When one of those two pipelines fails on a given day (transient
    upstream errors, type-cast failures, etc.) the corresponding
    ``instrument_daily_bar`` rows never land and the indicator calc on
    the next morning only sees half the universe. The companion
    ``run_a_share_indicator_fallback`` cron below re-runs the calc at
    17:00 — after both ETLs have finished and any retries inside
    ``run_with_retry`` have completed — to cover anything the 08:00
    run missed.

    Args:
        target_date: If provided, calculate indicators up to this date.
        full_history: If True, upsert indicators for every historical trade
            date instead of only the latest day. Useful for backfilling.
    """
    # Resolve target_date first: explicit value takes precedence; otherwise
    # infer from the latest A-share bar in instrument_daily_bar.
    with SessionLocal() as db:
        effective_date = _resolve_a_share_target_date(target_date, db)
        if effective_date is None:
            print(
                "⚠️ [SCHEDULER_WARN] A-share indicator calculation skipped: " "no A-share bars found"
            )
            return

    # Wait for the daily ETL lock to be released to avoid calculating
    # indicators while bars are still being written.
    with redis_lock(_LOCK_DAILY_PIPELINE, expire_seconds=3600, wait_timeout=1800) as acquired:
        if not acquired:
            print(
                "⚠️ [SCHEDULER_WARN] Indicator calculation skipped: could not acquire pipeline lock"
            )
            return

        # Avoid duplicate dispatch for the same date (08:00 main run vs 17:00 fallback).
        if not _dispatch_a_share_indicators(effective_date, full_history):
            print(
                f"⚠️ [SCHEDULER_WARN] A-share indicator calculation skipped: "
                f"task for {effective_date} (full_history={full_history}) is already running or reserved"
            )
            return

        print(
            f"[Scheduler] A-share indicator calculation task submitted "
            f"(target={effective_date}, full_history={full_history})"
        )


def run_a_share_indicator_fallback(target_date: date | None = None):
    """Defensive 17:00 re-run of A-share indicator calculation.

    The 08:00 cron entry for ``run_indicator_calculation`` runs *before*
    the 16:00 A-share stock daily-bar ETL, so on days when either of the
    two daily-bar pipelines (ETF at 15:30, STOCK at 16:00) fails or
    retries into the late afternoon, the morning indicator calc only
    sees half the universe and writes either ETF-only or STOCK-only
    records for that trade date.

    This fallback fires at 17:00 Asia/Shanghai — 1 hour after the stock
    ETL completes and after the fundamentals (16:30) run — and re-submits
    the same ``market_filter='A股'`` task so whatever bars are in
    ``instrument_daily_bar`` by 17:00 (both ETF and STOCK, assuming
    both ETLs finished) get processed into the ``etf_indicator`` table.

    The Celery task is idempotent: ``on_conflict_do_update`` upserts by
    (etf_code, trade_date), so a second run on the same trade date
    simply overwrites stale values without duplicating rows. A no-op
    (no new bars) is cheap (~10 s of SELECT-then-empty-UPSERT).

    Args:
        target_date: If provided, calculate indicators up to this date.
    """
    # Resolve target_date first: explicit value takes precedence; otherwise
    # infer from the latest A-share bar in instrument_daily_bar.
    with SessionLocal() as db:
        effective_date = _resolve_a_share_target_date(target_date, db)
        if effective_date is None:
            print("⚠️ [SCHEDULER_WARN] A-share indicator fallback skipped: " "no A-share bars found")
            return

    # Wait for the daily ETL lock to be released (covers any
    # ``run_with_retry`` still chewing on the 15:30 / 16:00 ETL).
    with redis_lock(_LOCK_DAILY_PIPELINE, expire_seconds=3600, wait_timeout=1800) as acquired:
        if not acquired:
            print(
                "⚠️ [SCHEDULER_WARN] A-share indicator fallback skipped: "
                "could not acquire pipeline lock"
            )
            return

        # Avoid duplicate dispatch for the same date (17:00 fallback vs 08:00 main run).
        if not _dispatch_a_share_indicators(effective_date, False):
            print(
                f"⚠️ [SCHEDULER_WARN] A-share indicator fallback skipped: "
                f"task for {effective_date} is already running or reserved"
            )
            return

        print(
            f"[Scheduler] A-share indicator fallback task submitted " f"(target={effective_date})"
        )


# ── Indicator completion gate (P0-1, 2026-10-25) ─────────────────────────────
#
# docs/dev-notes/20261025-backend-health-survey.md P0-1：08:00 指标任务经
# ``calculate_indicators.delay(...)`` 投递后，with 块结束即释放
# ``daily_pipeline`` 锁，但任务本身在 Celery 里还要跑 4-6h（SQL 后端逐
# chunk 渐进 commit）。评分(08:30)/信号(09:00) 只等锁 → 在半宇宙指标集
# 上算横截面百分位并落库。修复后下游**不再依赖锁**：先查 Celery 任务
# 成功尾部写的 Redis 完成标记（``app.tasks.indicator`` 模块），标记
# ready 再验覆盖率，未 ready 跳过本轮并安排延时重试（跳过必留日志）。
#
# 门控只覆盖 A 股链路：08:00 A 股指标任务是唯一小时级的长跑环节；
# US（05:30 投递、universe 小）与 CRYPTO（08:30、deliberate no-op 期
# rows=0）都不构成评分日终链的竞态瓶颈。标记 key 按 market 作用域
# 区分，A股标记不会放行全市场门控（见 ``indicator_done_key``）。
_INDICATOR_GATE_RETRY_MINUTES = 30
# 当日重试截止 20:00 (Asia/Shanghai)。与 17:00 A 股指标兜底的衔接：
# 17:00 ``run_a_share_indicator_fallback`` 会重新投递同日指标任务并在
# 完成时**覆写**完成标记；本重试链 17:30 / 18:00 / ... 持续探测，因此
# 兜底完成后同日评分/信号仍能补跑。截止 20:00 给兜底任务（正常 ~1h，
# 极端 6h 硬限）留出至少一次探测机会；再晚会撞 20:00 申万行业刷新等
# 晚间批次，无谓占用线程池。注意 job 的 misfire_grace_time=300，20:00
# 前投递的最后一次重试仍可能在 20:05 前后执行——这是刻意的容差。
_INDICATOR_GATE_DEADLINE = time(hour=20, minute=0)


def check_indicator_completion(market: str, target_date: date) -> tuple[bool, str | None]:
    """检查某市场某日的指标完成标记是否足以放行横截面计算。

    Returns:
        ``(ready, reason)``——ready=False 时 reason 说明缺什么（标记缺失 /
        status 非 success-partial / 覆盖率不足），供调用方写日志。
    """
    logger = logging.getLogger(__name__)
    key = indicator_done_key(market, target_date)
    try:
        client = get_redis_client()
        if market == "A股":
            raw, reserved = indicator_reservation.snapshot(client, target_date, key)
            if reserved:
                return False, f"indicator refresh reserved or running for {market} {target_date}"
        else:
            raw = client.get(key)
    except Exception:
        logger.exception("[indicator-gate] failed to read completion marker %s", key)
        return False, f"redis error reading {key}"
    if raw is None:
        return False, (
            f"completion marker missing: {key} "
            "(indicator task still running, killed before finishing, or marker expired)"
        )
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        return False, f"completion marker corrupt: {key}"
    if (
        not isinstance(payload, dict)
        or payload.get("market") != market
        or (payload.get("target_date") != target_date.isoformat())
    ):
        return False, f"completion marker scope mismatch: {key}"
    if payload.get("status") not in ("success", "partial"):
        return False, f"indicator task has no valid completion for {market} {target_date}"
    universe = payload.get("universe_count")
    rows = payload.get("indicator_rows")
    if (
        type(universe) is not int
        or type(rows) is not int
        or not 0 <= rows <= universe
        or not universe
    ):
        return False, f"completion marker has invalid counts: {key}"
    coverage = rows / universe
    if coverage < INDICATOR_MIN_COVERAGE:
        return False, (
            f"indicator coverage {rows}/{universe} = {coverage:.1%} < "
            f"{INDICATOR_MIN_COVERAGE:.0%} for {market} {target_date}"
        )
    return True, None


def _schedule_indicator_gate_retry(
    *,
    job_label: str,
    target_date: date,
    attempt: int,
    retry_fn: Any,
    now: datetime | None = None,
) -> bool:
    """安排一次性 30 分钟后的门控重试；当日 20:00 (Asia/Shanghai) 后放弃。

    Args:
        job_label: 日志 / job id 维度（score_calculation / signal_generation）。
        target_date: 被门控的指标日期（进 job id，避免跨日串链）。
        attempt: 当前尝试序号（仅日志用；重试链每次恰有一个 pending job，
            job id 按 label+date 固定 + replace_existing，天然防堆叠）。
        retry_fn: 无参可调用对象（``functools.partial`` 包好的下一次尝试）。
        now: 注入当前时间（测试用）；生产取 Asia/Shanghai 当前时刻。

    Returns:
        True = 已排期；False = 超过当日截止，已 log error 放弃（绝不无痕）。
    """
    logger = logging.getLogger(__name__)
    tz = ZoneInfo("Asia/Shanghai")
    current = now or datetime.now(tz)
    if current.tzinfo is None:
        current = current.replace(tzinfo=tz)
    else:
        current = current.astimezone(tz)
    next_at = current + timedelta(minutes=_INDICATOR_GATE_RETRY_MINUTES)
    deadline = current.replace(
        hour=_INDICATOR_GATE_DEADLINE.hour,
        minute=_INDICATOR_GATE_DEADLINE.minute,
        second=0,
        microsecond=0,
    )
    if next_at > deadline:
        logger.error(
            "[indicator-gate] giving up on %s for %s after %d attempt(s): "
            "indicator completion not satisfied before %s cutoff; "
            "no scores/signals will be written today",
            job_label,
            target_date,
            attempt + 1,
            deadline.isoformat(),
        )
        return False
    job_id = f"indicator_gate_retry:{job_label}:{target_date.isoformat()}"
    try:
        # 非 leader worker（scheduler 未 start）上 add_job 只是挂起 pending、
        # 永不执行——典型场景是运维在 API worker 上手动 run_now 触发被门控
        # 拦下。这里显式留 warning，避免「已排期」的错觉。
        if not getattr(scheduler, "running", False):
            logger.warning(
                "[indicator-gate] scheduler in this process is not running; "
                "retry job %s will only fire on the scheduler leader",
                job_id,
            )
        scheduler.add_job(
            retry_fn,
            trigger=DateTrigger(run_date=next_at),
            id=job_id,
            name=f"指标门控重试 {job_label} {target_date}",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        logger.warning(
            "[indicator-gate] %s deferred; one-shot retry #%d scheduled at %s " "(job_id=%s)",
            job_label,
            attempt + 1,
            next_at.isoformat(),
            job_id,
        )
        return True
    except Exception:
        # 非_leader worker 上 scheduler 未 start 时 add_job 只是挂起，
        # 不应抛错；真正异常（序列化 / jobstore）在这里兜底并留痕。
        logger.exception(
            "[indicator-gate] failed to schedule retry for %s %s", job_label, target_date
        )
        return False


def run_score_calculation(
    target_date: date | None = None, attempt: int = 0, *, require_close: bool = False
):
    """Run the daily ETF composite score calculation for all templates.

    ETLLog 由 :func:`_run_score_calculation_locked` 上的 ``@record_etl``
    记录（job_name="score_calculation"，与 scheduler job id 及运维面板
    ``_TRACKED_JOBS`` 对齐）。

    2026-10-25（P0-1）：调度路径（``target_date=None``）先过 A 股指标完成
    标记门控（见 ``check_indicator_completion``）——标记未 ready（缺失 /
    failed / 覆盖率 <95%）→ log warning 并跳过本轮，安排 30 分钟延时
    重试（当日 20:00 截止，见 ``_schedule_indicator_gate_retry``）。显式
    ``target_date``（回填脚本 / 运维补历史）不过门控：历史日期的指标集
    早已定型，而 Redis 标记只保留 8 天，门控只会误伤回填。``attempt``
    是重试链内部计数，外部调用无需传。

    Args:
        target_date: If provided, calculate scores for this date.
        attempt: Internal retry-chain counter (do not pass manually).
    """
    logger = logging.getLogger(__name__)
    gated_date: date | None = None
    if target_date is None:
        with SessionLocal() as db:
            gated_date = _resolve_a_share_target_date(None, db)
        if gated_date is None:
            print("⚠️ [SCHEDULER_WARN] Score calculation skipped: no A-share bars found")
            return
        if require_close:
            gated_date = _latest_a_share_close()
        ready, reason = check_indicator_completion("A股", gated_date)
        if not ready:
            logger.warning(
                "[indicator-gate] Score calculation deferred (attempt %d): %s",
                attempt,
                reason,
            )
            _schedule_indicator_gate_retry(
                job_label="score_calculation",
                target_date=gated_date,
                attempt=attempt,
                retry_fn=partial(run_score_calculation, None, attempt + 1, require_close=require_close),
            )
            return

    with redis_lock(_LOCK_DAILY_PIPELINE, expire_seconds=1800, wait_timeout=1800) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] Score calculation skipped: could not acquire pipeline lock")
            if gated_date is not None:
                # 门控已过、但 daily_pipeline 锁被（大概率仍在运行的信号
                # 生成）长期持有——同样走 30 分钟重试链，20:00 截止。
                _schedule_indicator_gate_retry(
                    job_label="score_calculation",
                    target_date=gated_date,
                    attempt=attempt,
                    retry_fn=partial(run_score_calculation, None, attempt + 1, require_close=require_close),
                )
            return
        # A same-day refresh can be dispatched while we wait for the pipeline.
        if gated_date is not None and not check_indicator_completion("A股", gated_date)[0]:
            _schedule_indicator_gate_retry(
                job_label="score_calculation",
                target_date=gated_date,
                attempt=attempt,
                retry_fn=partial(
                    run_score_calculation, None, attempt + 1, require_close=require_close
                ),
            )
            return
        return _run_score_calculation_locked(target_date)


@record_etl("score_calculation")
def _run_score_calculation_locked(target_date: date | None = None) -> dict[str, Any]:
    """在 ``daily_pipeline`` 锁内执行评分计算，并落一行 ETLLog。

    返回 dict 遵循 ``record_etl`` 约定：``written`` 为写入的评分行数，
    ``per_series`` 携带各 template 的行数供运维面板钻取。
    """
    with SessionLocal() as db:
        expected_crypto = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
        service = ScoringService(db)
        results = service.calculate_daily_scores(trade_date=target_date)
        total = sum(results.values())
        print(
            f"[Scheduler] Score calculation (target={target_date}): {total} scores across {len(results)} templates"
        )
        # Each template writes a row per scored instrument. Preserve the
        # actual market dates separately, even when one input slice is empty.
        windows = getattr(service, "last_score_windows", [])
        summary = {
            "written": total,
            "per_series": {str(tid): count for tid, count in results.items()},
            "score_windows": windows,
        }
        if not total:
            summary["partial_reason"] = "no_score_output"
        elif target_date is None and any(
            w["market"] == "CRYPTO" and w["date"] < expected_crypto for w in windows
        ):
            summary["partial_reason"] = "crypto_indicator_date_lag"
        elif any(not w["written"] for w in windows):
            summary["partial_reason"] = "empty_score_window"
        return summary


def run_sw_industry_index_refresh():
    """Refresh SW2021 一级行业指数回报 (Phase 3 sector rotation 数据源)。

    调度：每日 (mon-fri) 20:00 Asia/Shanghai。上游申万指数在白天
    时段发布，原周一 09:30 盘前跑永远拿不到最新交易日数据；改为
    每交易日 20:00，确保上游当天发布的数据当晚落库。
    通过 Celery 投递到 ``industry`` 队列，由 celery-worker-cninfo
    消费（队列默认并发 2，足够 31 个指数的 AKShare 拉取）。
    """
    from app.tasks.sw_industry import refresh_sw_industry_returns

    with redis_lock("sw_industry_index_refresh", expire_seconds=1800) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] SW industry index refresh skipped: lock in use")
            return
        result = refresh_sw_industry_returns.delay(lookback_days=400)
        print(f"[Scheduler] SW industry index refresh dispatched: task_id={result.id}")


def run_weekly_pool_reports():
    """Generate weekly reports for all ETF pools (Sunday 22:00)."""
    with redis_lock("weekly_pool_reports", expire_seconds=3600) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] Weekly pool reports skipped: lock in use")
            return
        # Fetch the pool list in a short session; each report gets its own
        # session so a long-running report does not hold a connection while
        # other reports are being generated. Soft-deleted pools are excluded
        # so deleting a pool also stops its weekly reports (previously the
        # unfiltered query kept generating orphan reports for deleted pools).
        with SessionLocal() as db:
            pool_ids = [
                p.id for p in db.query(ETFPools).filter(ETFPools.deleted_at.is_(None)).all()
            ]

        for pool_id in pool_ids:
            try:
                with SessionLocal() as db:
                    service = ReportService(db)
                    metadata = service.generate_pool_report(
                        pool_id=pool_id,
                        report_type="pool_weekly",
                        format="html",
                    )
                print(f"[Scheduler] Weekly report for pool {pool_id}: {metadata.status}")
            except Exception as e:
                # P1-3：与调度循环同款可观测性——warning + 失败计数器
                # （原先仅 print，docker logs 检索无级别、无聚合维度）。
                _record_loop_failure("weekly_pool_reports", f"pool:{pool_id}", e)


def run_research_reminders():
    """Notify only users who explicitly enabled the daily email."""
    from app.services.research_desk import daily_mail

    with redis_lock("research_reminders", expire_seconds=1800) as acquired:
        if acquired:
            with SessionLocal() as db:
                return daily_mail(db)
    return 0


def run_report_delivery():
    from app.services.digest.delivery import dispatch_pending

    dispatch_pending()


def _run_opportunity_radar(period, *, archive=False):
    from app.services.digest.radar import publish_edition

    with redis_lock(period + "ly_opportunity_radar", expire_seconds=1800) as acquired:
        if not acquired:
            return {"skipped": True, "skip_reason": "lock_busy", "written": 0}
        with SessionLocal() as db:
            result = publish_edition(db, period=period, archive=archive)
    if result["written"] and not archive:
        run_report_delivery()
    return result


@record_etl("research_notebooks", source="news_article")
def run_research_notebooks():
    from app.services.digest.specialists import publish

    with redis_lock("research_notebooks", expire_seconds=1800) as acquired:
        if not acquired:
            return {"skipped": True, "skip_reason": "lock_busy", "written": 0}
        with SessionLocal() as db:
            return publish(db)


@record_etl("weekly_opportunity_radar", source="news_article")
def run_weekly_opportunity_radar():
    return _run_opportunity_radar("week")


@record_etl("monthly_opportunity_radar", source="news_article")
def run_monthly_opportunity_radar():
    return _run_opportunity_radar("month")


@record_etl("quarterly_opportunity_radar", source="news_article")
def run_quarterly_opportunity_radar():
    return _run_opportunity_radar("quarter")


def run_daily_digest(target_date: date | None = None, *, repair_failed: bool = False):
    """每日 06:30 (Asia/Shanghai) 生成 AI 综合研报（Daily Digest，B4）。

    骨架对齐 ``run_weekly_pool_reports``：``redis_lock("daily_digest")``
    防并发双写（同日重生成是 upsert，锁保证不会交错写），独立
    SessionLocal，异常捕获不炸调度器。ETLLog 由
    :func:`_run_daily_digest_locked` 上的 ``@record_etl`` 记录。

    通知说明：``DailyDigestService.generate()`` 的成功路径内部已调用
    ``notify()``（其内部 try/except，通知失败只记日志），所以这里
    **不重复调用 notify**——否则邮件 / Telegram 会双发。
    """
    with redis_lock("daily_digest", expire_seconds=3600) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] Daily digest skipped: lock in use")
            return
        return _run_daily_digest_locked(target_date, repair_failed=repair_failed)


@record_etl("daily_digest")
def _run_daily_digest_locked(target_date: date | None = None, *, repair_failed: bool = False) -> dict[str, Any]:
    """在 ``daily_digest`` 锁内执行生成，并落一行 ETLLog。

    ETLLog 状态语义（对齐 ``record_etl`` 的 dict 约定）：
    - ``generate()`` 整体异常（其内部已落 status=failed 并 re-raise）
      → 捕获后返回 ``{"error": ...}``，ETLLog 记 failed，异常不再
      外抛（调度器不炸）；
    - digest status=partial → ``failed`` 列表带失败章节 key，ETLLog
      记 partial；
    - 否则 success，records_count=1（全局一份报告）。
    """
    from app.services.digest.collector import SHANGHAI
    from app.services.digest.public_brief import EDITION
    from app.services.digest.service import DailyDigestService, trial_replay_blocked

    with SessionLocal() as db:
        try:
            # Recheck under the shared daily lock, including scheduler/admin replays.
            day = target_date or datetime.now(SHANGHAI).date()
            if not repair_failed and trial_replay_blocked(db, day):
                return {"written": 0, "skipped": True, "skip_reason": "personal_trial_existing_digest"}
            service = DailyDigestService(db)
            digest = service.generate(day, repair_failed=True) if repair_failed else service.generate(day)
            meta = digest.data_snapshot_json or {}
            status = digest.status
            data_only = (digest.data_snapshot_json or {}).get("edition") == EDITION
            failed_sections = [
                s.get("key", "?")
                for s in (digest.sections_json or [])
                if s.get("status") == "failed"
            ]
        except Exception as exc:
            logging.getLogger(__name__).exception("Daily digest generation failed: %s", exc)
            return {"written": 0, "error": str(exc)[:500]}

    result: dict[str, Any] = {"written": 1}
    if status == "partial":
        if meta.get("edition") == "m3_daily" and not failed_sections:
            result["partial_reason"] = "coverage_gaps" if meta.get("coverage_gaps") else "length_check"
        elif data_only and not failed_sections:
            result["partial_reason"] = EDITION
        else:
            result["failed"] = failed_sections or ["unknown_sections"]
    if meta.get("review", {}).get("status") in ("pending", "held", "insufficient"):
        result["partial_reason"] = "review_" + meta["review"]["status"]
    elif meta.get("review", {}).get("status") == "passed":
        run_report_delivery()
    print(f"[Scheduler] Daily digest generated: status={status}")
    return result


def run_us_etf_discovery():
    """Run the US ETF discovery pipeline (weekly Sunday 01:00).

    Fetches the curated US ETF list from Finnhub and upserts them as
    instrument_type="ETF", market="US" into etf_info, keeping category
    metadata in sync.
    """
    with redis_lock("us_etf_discovery", expire_seconds=7200) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] US ETF discovery skipped: lock in use")
            return
        with SessionLocal() as db:
            pipeline = USEtfDiscoveryPipeline(db)
            result = pipeline.run_with_retry(max_attempts=2)
            print(
                f"[Scheduler] US ETF discovery: success={result.success}, "
                f"records={result.records}"
            )


def run_us_stock_discovery():
    """Run the US stock discovery pipeline (weekly Sunday 02:00).

    Fetches S&P 500 constituents from FMP and upserts them as
    instrument_type="STOCK", market="US" into etf_info.
    """
    with redis_lock("us_stock_discovery", expire_seconds=7200) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] US stock discovery skipped: lock in use")
            return
        with SessionLocal() as db:
            pipeline = USStockDiscoveryPipeline(db)
            result = pipeline.run_with_retry(max_attempts=2)
            print(
                f"[Scheduler] US stock discovery: success={result.success}, "
                f"records={result.records}"
            )


def run_us_stock_enrichment():
    """Run the US stock metadata enrichment pipeline (daily 02:30).

    Backfills missing sector/industry/category for US individual stocks
    from the public S&P 500 CSV.  Uses a small batch size to stay
    within upstream rate limits and to finish quickly.
    """
    with redis_lock("us_stock_enrichment", expire_seconds=1800) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] US stock enrichment skipped: lock in use")
            return
        with SessionLocal() as db:
            pipeline = USStockEnrichmentPipeline(db, batch_size=200)
            result = pipeline.run_with_retry(max_attempts=2)
            print(
                f"[Scheduler] US stock enrichment: success={result.success}, "
                f"records={result.records}"
            )


@record_etl("etf_market_scan")
def run_etf_scan():
    """Track scheduler execution separately from ETFScanLog change details."""
    with redis_lock("etf_scan", expire_seconds=7200) as acquired:
        if not acquired:
            return {"skipped": True, "skip_reason": "lock_in_use", "written": 0}
        with SessionLocal() as db:
            service = ETFScannerService(db)
            result = service.scan_market()
            if not result.get("success"):
                reason = "empty_universe" if result.get("error") == "empty_universe" else "scan_failed"
                return {"written": 0, "error": reason}
            total = (
                len(result.get("new", []))
                + len(result.get("delisted", []))
                + len(result.get("changed", []))
            )
            return {"written": total}


def run_etf_metadata_enrichment():
    """Run the ETF metadata enrichment pipeline (Sunday 04:00).

    Fills missing ETF product metadata (manager, category, underlying index,
    fund size, inception_date, list_date) from Tushare fund_basic.
    """
    with redis_lock("etf_metadata_enrichment", expire_seconds=7200) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] ETF metadata enrichment skipped: lock in use")
            return
        with SessionLocal() as db:
            pipeline = ETFMetadataEnrichmentPipeline(db)
            result = pipeline.run_with_retry(max_attempts=2)
            print(
                f"[Scheduler] ETF metadata enrichment: "
                f"success={result.success}, records={result.records}"
            )


def run_etf_holdings():
    """Run the A-share ETF top-10 holdings pipeline (daily 07:00 Asia/Shanghai).

    Eastmoney F10 leads, followed by one Tushare period pull and
    targeted filing / Akshare fallbacks. Conflicting snapshots are
    withheld; retries never delete historical holdings.
    """
    with redis_lock("etf_holdings", expire_seconds=7200) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] ETF holdings skipped: lock in use")
            return
        with SessionLocal() as db:
            pipeline = ETFHoldingsPipeline(db, bounded_fetch=True)
            result = pipeline.run_with_retry(max_attempts=2)
            print(
                f"[Scheduler] ETF holdings: " f"success={result.success}, records={result.records}"
            )


def run_listing_events():
    """Refresh the listing_events table from Tushare (daily 09:30).

    Free-tier users are gracefully handled: the pipeline falls back to
    stock_basic + 30-day window when ``new_share`` is denied.
    """
    with redis_lock("listing_events_daily", expire_seconds=3600, wait_timeout=600) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] Listing events refresh skipped: lock in use")
            return
        with SessionLocal() as db:
            pipeline = ListingEventsPipeline(db)
            result = pipeline.run_with_retry(max_attempts=2)
            print(
                f"[Scheduler] Listing events refresh: "
                f"success={result.success}, records={result.records}"
            )


def run_crypto_etl(target_date: date | None = None):
    """Run the cryptocurrency daily ETL pipeline.

    Crypto markets are 24/7.  Runs at 00:05 UTC daily to capture the
    previous day's complete daily candle (midnight UTC boundary).

    Args:
        target_date: If provided, fetch bars for this date instead of yesterday.
    """
    with redis_lock("crypto_daily_pipeline", expire_seconds=3600) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] Crypto ETL skipped: lock in use")
            return

        with SessionLocal() as db:
            pipeline = CryptoDailyPipeline(db, target_date=target_date)
            result = pipeline.run_with_retry(max_attempts=3)
            print(
                f"[Scheduler] Crypto ETL (target={target_date}): "
                f"success={result.success}, records={result.records}"
            )


def run_crypto_indicator_calculation(target_date: date | None = None):
    """Run indicator calculation for cryptocurrency instruments.

    Waits for the crypto ETL lock to be released before calculating.

    The wait window is aligned with the ETL lock TTL: the 08:05 crypto ETL
    holds ``crypto_daily_pipeline`` with ``expire_seconds=3600`` (expires
    09:05 at the latest), so this job must wait up to 2100s from 08:30 to
    cover the full window. The previous 1800s timeout gave up at 09:00 —
    five minutes before lock expiry — which silently skipped the dispatch
    every day the ETL ran long (e.g. when api.binance.com was geo-blocked
    and every request burned a 30s timeout across all retry attempts).

    Note: while ``instrument_daily_bar`` has zero CRYPTO rows (the current
    production state until the Binance failover fix lands), the dispatched
    Celery task is a deliberate no-op: ``batch_calculate_indicators``
    filters to codes that actually have bars and upserts idempotently, so
    it writes 0 indicator rows and a ``crypto_indicator_calculation``
    ETLLog entry with records_count=0.

    Args:
        target_date: If provided, calculate indicators up to this date.
    """
    with redis_lock("crypto_daily_pipeline", expire_seconds=3600, wait_timeout=2100) as acquired:
        if not acquired:
            print(
                "⚠️ [SCHEDULER_WARN] Crypto indicator calculation skipped: "
                "could not acquire pipeline lock"
            )
            return

        target_date = target_date or datetime.now(UTC).date() - timedelta(days=1)
        calculate_indicators.delay(
            target_date=target_date.isoformat(),
            full_history=False,
            market_filter="CRYPTO",
        )
        print(f"[Scheduler] Crypto indicator calculation task submitted (target={target_date})")


def run_futures_contract_refresh():
    """Refresh the futures main contract list (monthly day-1 at 03:00)."""
    with redis_lock("futures_contracts_refresh", expire_seconds=3600) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] Futures contract refresh skipped: lock in use")
            return
        with SessionLocal() as db:
            pipeline = FuturesContractDiscoveryPipeline(db, bounded_fetch=True)
            result = pipeline.run_with_retry(max_attempts=2)
            print(
                f"[Scheduler] Futures contract refresh: success={result.success}, "
                f"records={result.records}"
            )


def run_futures_daily(target_date: date | None = None):
    """Run the futures daily bars ETL pipeline.

    Scheduled at 16:30 Asia/Shanghai — 30 minutes after Chinese commodity
    futures markets close.
    """
    with redis_lock("futures_daily", expire_seconds=3600) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] Futures daily skipped: lock in use")
            return
        with SessionLocal() as db:
            pipeline = FuturesDailyPipeline(db, target_date=target_date, bounded_fetch=True)
            result = pipeline.run_with_retry(max_attempts=2)
            print(
                f"[Scheduler] Futures daily (target={target_date}): "
                f"success={result.success}, records={result.records}"
            )


def run_sec_edgar_daily():
    """Refresh SEC EDGAR filings (weekly Saturday 06:00 UTC).

    Walks the cached SEC ticker directory in batches (default 50 tickers
    per run) and upserts 10-K / 10-Q / 20-F filings into the
    ``sec_filings`` table.  Best-effort — single ticker failures do not
    abort the batch.
    """
    with redis_lock("sec_edgar_daily", expire_seconds=7200) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] SEC EDGAR refresh skipped: lock in use")
            return
        with SessionLocal() as db:
            pipeline = SecEdgarPipeline(db, batch_size=50)
            result = pipeline.run_with_retry(max_attempts=1)
            print(
                f"[Scheduler] SEC EDGAR refresh: "
                f"success={result.success}, records={result.records}"
            )


def run_microstructure_daily():
    """Refresh A-share micro-structure tables (daily 19:30 Asia/Shanghai).

    Runs the 4 sub-tasks (LHB / HSGT / margin / restricted) each in
    its own try/except guard — one failure does not abort the others.
    """
    with redis_lock("microstructure_daily", expire_seconds=3600) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] Microstructure refresh skipped: lock in use")
            return
        with SessionLocal() as db:
            pipeline = MicrostructurePipeline(db)
            result = pipeline.run_with_retry(max_attempts=1)
            print(
                f"[Scheduler] Microstructure refresh: "
                f"success={result.success}, records={result.records}"
            )


@record_etl("etf_shares_previous")
def run_previous_etf_shares():
    """One dated read before market open. No spot prices or new snapshots."""
    with redis_lock("fund_flow_daily", expire_seconds=600) as acquired:
        if not acquired:
            return {"skipped": True, "skip_reason": "collector_busy"}
        with SessionLocal() as db:
            return FundFlowPipeline(db).complete_previous_shares()


def run_fund_flow_daily():
    """Refresh A-share fund-flow tables (daily 17:30 Asia/Shanghai).

    4 个 sub-task (individual / sector / etf / signals) 各自独立 try/except，
    单源失败不阻塞其他数据源。  调度时间设在 A 股收盘 15:00 之后 2.5 小时，
    既能拿到当天的稳定数据，又在 19:30 microstructure 之前完成。
    """
    with redis_lock("fund_flow_daily", expire_seconds=3600) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] Fund-flow refresh skipped: lock in use")
            return
        with SessionLocal() as db:
            pipeline = FundFlowPipeline(db)
            result = pipeline.run_with_retry(max_attempts=1)
            print(
                f"[Scheduler] Fund-flow refresh: "
                f"success={result.success}, records={result.records}, "
                f"warnings={len(result.warnings)}"
            )


def run_market_fund_flow_daily(target_date: date | None = None):
    """Refresh 大盘资金流表 (daily 18:35 Asia/Shanghai)。

    在 ``fund_flow_daily`` (17:30) 之后执行，确保 ``individual_fund_flow``
    已落地，可据此派生沪市/深市净流入。写入 ``market_fund_flow`` 的
    ``ALL`` / ``SH`` / ``SZ`` 三行（不依赖 microstructure_daily）。
    """
    with redis_lock("market_fund_flow_daily", expire_seconds=3600) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] Market fund-flow refresh skipped: lock in use")
            return
        with SessionLocal() as db:
            pipeline = MarketFundFlowPipeline(db, target_date=target_date)
            result = pipeline.run_with_retry(max_attempts=2)
            print(
                f"[Scheduler] Market fund-flow refresh: "
                f"success={result.success}, records={result.records}, "
                f"warnings={len(result.warnings)}"
            )


def run_search_trends_daily():
    """Refresh Xueqiu-derived search-trend observations (daily 03:00 Asia/Shanghai).

    Pulls one observation per (rotated) keyword for each of the two
    slots — ``baidu`` → Xueqiu 关注排行榜, ``google`` → Xueqiu
    分享交易排行榜 — and upserts into the ``search_trends`` table.
    Xueqiu is fast (~1-2s per slot) so the daily refresh covers the
    full keyword registry in a single run.
    """
    with redis_lock("search_trends_daily", expire_seconds=1800) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] Search trends refresh skipped: lock in use")
            return
        with SessionLocal() as db:
            pipeline = SearchTrendsPipeline(db)
            result = pipeline.run_with_retry(max_attempts=1)
            print(
                f"[Scheduler] Search trends refresh: "
                f"success={result.success}, records={result.records}"
            )


def run_china_macro_refresh():
    """Refresh China macro indicators (akshare).

    Pulls GDP / CPI / PPI / M2 / PMI / SHIBOR / RRR from akshare's
    ``macro_china_*`` family and upserts into the macro_indicator table.
    Best-effort: per-series failures are logged inside
    ``run_china_macro_refresh`` and never crash the scheduler.
    """
    from app.services.macro.scheduler import run_china_macro_refresh as _run

    with redis_lock("china_macro_daily", expire_seconds=3600) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] China macro refresh skipped: lock in use")
            return
        try:
            result = _run()
            print(
                f"[Scheduler] China macro refresh: written={result.get('written', 0)}, "
                f"fetched={result.get('fetched', 0)}, "
                f"failed={result.get('failed', [])}"
            )
        except Exception as exc:  # pragma: no cover - last-resort guard
            print(f"[Scheduler] China macro refresh crashed: {exc}")


def run_global_indices_refresh():
    """Refresh global market indices (Phase 5d).

    Pulls Hang Seng / Nikkei / DAX / FTSE / CAC / ASX / KOSPI / TWSE
    / NIFTY / SENSEX via yfinance and 上证综指 / 深证成指 / 沪深300 via
    akshare, then upserts every observation into the ``macro_indicator``
    table tagged with ``region='global'``.  Best-effort: per-ticker
    failures are logged inside ``run_global_indices_refresh`` and
    never crash the scheduler.

    Runs daily at 17:00 Asia/Shanghai — after the HKEX closing
    auction ends (~16:10) and after Sina publishes the current-day
    A-share index daily bars, so the most recent Hong Kong / Japan /
    Australia / A-share closes are settled.
    """
    from app.services.macro.global_indices_fetcher import (
        run_global_indices_refresh as _run,
    )

    with redis_lock("global_indices_daily", expire_seconds=3600) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] Global indices refresh skipped: lock in use")
            return
        try:
            result = _run()
            print(
                f"[Scheduler] Global indices refresh: "
                f"written={result.get('written', 0)}, "
                f"fetched={result.get('fetched', 0)}, "
                f"failed={result.get('failed', [])}, "
                f"per_source={result.get('per_source', {})}"
            )
        except Exception as exc:  # pragma: no cover - last-resort guard
            print(f"[Scheduler] Global indices refresh crashed: {exc}")


def run_us_profile_pilot():
    """Bounded daily refresh after US close. Stop when the reviewed directory expires."""
    from app.scripts.us_profile import refresh
    from app.services.us_profile import CORE

    with redis_lock("us_profile_pilot", expire_seconds=600) as acquired:
        if acquired:
            refresh(list(CORE), apply=True)


@record_etl("us_profile_rotation")
def run_us_profile_rotation():
    from app.scripts.us_profile import refresh_rotation
    from app.services.us_profile import NY, is_closed, plan_common, rotating_batch

    now = datetime.now(UTC)
    day = now.astimezone(NY).date()
    if is_closed(day):
        return {"skipped": True, "skip_reason": "closed"}
    with redis_lock("us_profile_pilot", expire_seconds=600) as acquired:
        if not acquired:
            return {"skipped": True, "skip_reason": "collector_busy"}
        with SessionLocal() as db:
            plan = plan_common(db, now)
        batch = rotating_batch(plan, day)
        if not batch:
            return {"skipped": True, "skip_reason": "no_verified_candidates"}
        return refresh_rotation(batch, day)


def run_discovery_weekly():
    from app.services.discovery_editions import publish_weekly

    with redis_lock("discovery_editions_weekly", expire_seconds=900) as acquired:
        if acquired:
            with SessionLocal() as db:
                count = publish_weekly(db)
                db.commit()
                print(f"[Scheduler] discovery_editions_weekly: published={count}")


def run_product_updates():
    from app.services.product_updates import dispatch_weekly_updates

    with redis_lock("product_updates_weekly", expire_seconds=600) as acquired:
        if acquired:
            dispatch_weekly_updates()


def run_research_reports_daily():
    """Refresh research_reports (daily 18:00 Asia/Shanghai).

    Walks active A-share individual stocks, fetches recent analyst
    reports from Eastmoney (via akshare), and upserts them into the
    ``research_reports`` table. Safe to re-run thanks to the unique
    constraint on ``(ts_code, title, publish_date)``.
    """

    with redis_lock("research_reports_daily", expire_seconds=3600) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] Research-reports refresh skipped: lock in use")
            return
        with SessionLocal() as db:
            pipeline = ResearchReportsPipeline(db)
            result = pipeline.run_with_retry(max_attempts=2)
            print(
                f"[Scheduler] Research-reports daily: "
                f"success={result.success}, records={result.records}"
            )


def run_summarize_pending_reports():
    """LLM-summarize (MiniMax default) up to 20 unsummarized reports (every 2h).

    Idempotent: only touches rows where ``summary IS NULL``. Rows that
    fail (timeout / 429 / no API key) are left for the next run.
    """
    from app.services.research_report_service import ResearchReportService

    with redis_lock("research_reports_summarize", expire_seconds=1800) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] Research-reports summarize skipped: lock in use")
            return
        from app.services.llm import trial

        with trial.scheduled("report_summary") as ready, SessionLocal() as db:
            if not ready:
                return
            service = ResearchReportService(db)
            count = service.summarize_pending_reports(batch_size=20, max_per_run=20)
            print(f"[Scheduler] Research-reports summarize: {count} summarized")


def run_paper_trade_market_update():
    """Update market values for all active paper-trade positions (hourly).

    Fetches latest Binance prices and recalculates unrealized PnL for every
    position with quantity > 0 across all active accounts.
    """
    with redis_lock("paper_trade_market_update", expire_seconds=600) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] Paper trade market update skipped: lock in use")
            return
        with SessionLocal() as db:
            from app.services.paper_trading_service import PaperTradingService

            service = PaperTradingService(db)
            updated = service.update_market_values()
            print(f"[Scheduler] Paper trade market update: {updated} positions refreshed")


def _paper_window():
    return datetime.now(ZoneInfo("Asia/Shanghai"))


def _paper_key(day):
    return f"ad:paper:signals:{day.isoformat()}"


def _publish_signal_completion(day, close, result):
    # Only invoked by the scheduled close-gated producer, inside the pipeline lock.
    if (
        not isinstance(result, dict)
        or type(result.get("written")) is not int
        or result["written"] <= 0
        or any(result.get(k) for k in ("failed", "error", "skipped", "partial_reason"))
        or day != _paper_window().date()
        or close != _latest_a_share_close()
    ):
        return
    get_redis_client().set(_paper_key(day), close.isoformat(), ex=86400)


def run_paper_trade_auto(*, require_signals=False):
    """Auto-execute paper trades from today's BUY/SELL signals.

    Runs once daily after signal generation.  Each BUY signal allocates ~10%
    of account equity; each SELL signal closes the full position.

    Waits for the daily_pipeline lock (held by signal generation at 09:00)
    to be released before executing, ensuring signals are fully generated.
    """
    # A free lock alone does not prove that a deferred signal run has finished.
    day = _paper_window().date()
    with redis_lock(
        _LOCK_DAILY_PIPELINE, expire_seconds=3600, wait_timeout=None if require_signals else 3600
    ) as acquired:
        if not acquired:
            logging.getLogger(__name__).info("paper_trade_auto deferred: pipeline busy")
            return
        if require_signals:
            key = _paper_key(day)
            client = get_redis_client()
            if client.get(key) != _latest_a_share_close().isoformat():
                logging.getLogger(__name__).info("paper_trade_auto deferred: signals not ready")
                return
            if client.exists(key + ":claimed"):
                return

    with paper_trade_lease() as lease:
        if lease is None:
            print("⚠️ [SCHEDULER_WARN] Paper trade auto skipped: lock in use")
            return
        if require_signals:
            # Consume only after obtaining the lease. A crash after claiming must
            # be reviewed, never replay an ambiguous account batch automatically.
            stamp = _paper_window()
            if (
                stamp.date() != day
                or not 570 <= stamp.hour * 60 + stamp.minute < 720
                or client.get(key) != _latest_a_share_close().isoformat()
                or not client.set(key + ":claimed", "1", nx=True, ex=86400)
            ):
                return
        with PaperRunProgress() as progress:
            # Fetch account IDs in a short session; each account trades in its own
            # session so a long-running trade does not hold a connection.
            with SessionLocal() as db:
                from app.services.paper_trading_service import PaperTradingService

                service = PaperTradingService(db)
                account_ids = [acct.id for acct in service.scheduled_accounts()]

            for account_id in account_ids:
                try:
                    with SessionLocal() as db:
                        service = PaperTradingService(db)
                        lease.checkpoint()
                        service.progress = progress
                        service.quote_lease = lease
                        service.auto_trade_from_signals(account_id, scheduler_lease=lease)
                except (PaperLeaseLost, PaperBudgetExpired):
                    raise
                except Exception as exc:
                    progress.counts["account_errors"] += 1
                    # Keep the existing dated failure counter, never log the account
                    # identifier, exception message, provider payload or order details.
                    _record_loop_failure("paper_trade_auto", f"account_error:{type(exc).__name__}")


def _close_scores_ready(day: date) -> bool:
    """Check coverage on one snapshot. This does not certify a specific scoring run."""
    from sqlalchemy import func, select

    from app.models.etf import ETFIndicator
    from app.models.scoring import ETFScore, ScoreTemplate

    # Missing or ambiguous defaults yield NULL and cannot release the gate.
    template = (
        select(func.min(ScoreTemplate.id))
        .where(ScoreTemplate.is_default.is_(True))
        .having(func.count() == 1)
        .scalar_subquery()
    )
    active = (ETFInfo.status == "active", ETFInfo.market == "A股")
    total_active = (
        select(func.count()).select_from(ETFInfo).where(*active).correlate(None).scalar_subquery()
    )
    with SessionLocal() as db:
        total, scored = (
            db.query(total_active, func.count(func.distinct(ETFScore.etf_code)))
            .select_from(ETFScore)
            .join(ETFInfo, ETFScore.etf_code == ETFInfo.code)
            .join(
                ETFIndicator,
                (ETFIndicator.etf_code == ETFScore.etf_code)
                & (ETFIndicator.trade_date == ETFScore.trade_date),
            )
            .filter(
                *active,
                ETFScore.trade_date == day,
                ETFScore.template_id == template,
                ETFScore.composite_score.isnot(None),
            )
            .one()
        )
        return bool(total and scored >= total * INDICATOR_MIN_COVERAGE)


def _signal_inputs_ready(day: date, require_close: bool) -> tuple[bool, str | None]:
    ready, reason = check_indicator_completion("A股", day)
    if ready and require_close and not _close_scores_ready(day):
        return False, f"insufficient matching A-share default score coverage for {day}"
    return ready, reason


def run_signal_generation(
    target_date: date | None = None, attempt: int = 0, *, require_close: bool = False
):
    """Generate trading signals for all active strategies (daily 09:00).

    ETLLog 由 :func:`_run_signal_generation_locked` 上的 ``@record_etl``
    记录（job_name="signal_generation"，与 scheduler job id 及运维面板
    ``_TRACKED_JOBS`` 对齐）。

    Scheduled runs wait for the indicator refresh. The daily close path also
    checks default score coverage before and after waiting for the pipeline
    lock. These are workflow prerequisites, not strategy input provenance.
    Explicit dates retain manual backfill semantics.

    Args:
        target_date: If provided, generate signals for this date instead of today.
        attempt: Internal retry-chain counter (do not pass manually).
    """
    logger = logging.getLogger(__name__)

    def defer(day: date, reason: str | None) -> None:
        logger.warning(
            "[indicator-gate] Signal generation deferred (attempt %d): %s", attempt, reason
        )
        _schedule_indicator_gate_retry(
            job_label="signal_generation",
            target_date=day,
            attempt=attempt,
            retry_fn=partial(run_signal_generation, None, attempt + 1, require_close=require_close),
        )

    if target_date is None:
        with SessionLocal() as db:
            gated_date = _resolve_a_share_target_date(None, db)
        if gated_date is None:
            print("⚠️ [SCHEDULER_WARN] Signal generation skipped: no A-share bars found")
            return
        if require_close:
            gated_date = _latest_a_share_close()
        ready, reason = _signal_inputs_ready(gated_date, require_close)
        if not ready:
            defer(gated_date, reason)
            return

    # Short-lived session: only read config and the instrument universe.
    with SessionLocal() as db:
        # Query active strategy configs directly (bypass StrategyService which
        # requires user_id scoping — the scheduler operates system-wide).
        active_configs = db.query(StrategyConfig).filter(StrategyConfig.is_active.is_(True)).all()
        active_strategies = [
            {
                "id": s.id,
                "strategy_type": s.strategy_type,
                "params": s.params,
            }
            for s in active_configs
        ]

        # Get all active instruments (ETFs, stocks, crypto).
        etfs = db.query(ETFInfo).filter(ETFInfo.status == "active").all()

    expire_seconds = max(1800, min(14400, len(active_strategies) * len(etfs) * 2))

    with redis_lock(
        _LOCK_DAILY_PIPELINE, expire_seconds=expire_seconds, wait_timeout=1800
    ) as acquired:
        if target_date is None:
            latest = _latest_a_share_close() if require_close else gated_date
            if not acquired or latest != gated_date:
                defer(latest, "pipeline lock unavailable" if not acquired else "close changed")
                return
            ready, reason = _signal_inputs_ready(latest, require_close)
            if not ready:
                defer(latest, reason)
                return
        elif not acquired:
            logger.warning("Signal generation could not acquire the pipeline lock")
            return

        scheduled = require_close and target_date is None
        if scheduled:
            from app.services.signal_quality import scheduled_closes, scheduled_universe

            stamp = _paper_window()
            day = stamp.date()
            get_redis_client().delete(_paper_key(day))
            closes = scheduled_closes(day, stamp)
            if closes["cn_a"] != gated_date:
                return
            with SessionLocal() as db:
                etfs, excluded = scheduled_universe(db, etfs, closes)
            result = _run_signal_generation_locked(
                active_strategies,
                etfs,
                day,
                close_evidence={
                    "required": {k: v.isoformat() for k, v in closes.items()},
                    "excluded": excluded,
                    "admitted": len(etfs),
                },
            )
        else:
            result = _run_signal_generation_locked(active_strategies, etfs, target_date)
        if scheduled:
            _publish_signal_completion(day, gated_date, result)
        return result


@record_etl("signal_generation")
def _run_signal_generation_locked(
    active_strategies: list[dict[str, Any]],
    etfs: list[ETFInfo],
    target_date: date | None = None,
    *,
    close_evidence: dict | None = None,
) -> dict[str, Any]:
    """在 ``daily_pipeline`` 锁内生成信号，并落一行 ETLLog。

    返回 dict 遵循 ``record_etl`` 约定：``written`` 为生成的信号总数；
    单策略 / 单标的失败不中断整轮（与改造前行为一致），失败项收集进
    ``failed``（封顶 50 条，避免 extra_data 膨胀）使 ETLLog 记 partial。
    """
    # Create a fresh session for the actual signal generation so the
    # config-reading session in the caller can be closed promptly.
    with SessionLocal() as db:
        signal_service = SignalService(db)
        trade_date = target_date or date.today()
        total_signals = 0
        failed_items: list[str] = []
        etf_codes = [e.code for e in etfs]
        # Scheduler-generated signals are system-wide: user_id stays NULL so
        # every authenticated user can see them (see SignalService.get_signals).
        default_user_id = None

        for strategy in active_strategies:
            strategy_type = strategy["strategy_type"]
            params = strategy["params"]
            strategy_id = strategy["id"]

            strategy_class = StrategyRegistry.get(strategy_type)
            is_cross_sectional = (
                strategy_class is not None and strategy_class.family == "cross_sectional"
            )

            try:
                if is_cross_sectional:
                    signals = signal_service.generate_signals_universe(
                        strategy_id=strategy_id,
                        etf_codes=etf_codes,
                        strategy_type=strategy_type,
                        params=params,
                        trade_date=trade_date,
                        user_id=default_user_id,
                    )
                    total_signals += len(signals)
                else:
                    for etf in etfs:
                        try:
                            signals = signal_service.generate_signals(
                                strategy_id=strategy_id,
                                etf_code=etf.code,
                                strategy_type=strategy_type,
                                params=params,
                                trade_date=trade_date,
                                user_id=default_user_id,
                            )
                            total_signals += len(signals)
                        except Exception as e:
                            # P1-3：单标的失败不中断整轮（failed_items 仍记
                            # partial），但额外 warning + 失败计数器，杜绝
                            # 「数百标的静默失败零可观测」。
                            _record_loop_failure("signal_generation", f"etf:{etf.code}", e)
                            if len(failed_items) < 50:
                                failed_items.append(f"etf:{etf.code}")
            except Exception as e:
                _record_loop_failure("signal_generation", f"strategy:{strategy_id}", e)
                if len(failed_items) < 50:
                    failed_items.append(f"strategy:{strategy_id}")

        print(
            f"[Scheduler] Signal generation (target={target_date}): {total_signals} signals generated"
        )
        result: dict[str, Any] = {"written": total_signals}
        if close_evidence is not None:
            result["per_source"] = {"close_evidence": close_evidence}
        if failed_items:
            result["failed"] = failed_items
        return result


def run_cninfo_reports_daily():
    """Dispatch the shared disclosure catalogue and priority PDF refresh."""
    from app.tasks.cninfo import refresh_disclosures

    with redis_lock("cninfo_reports_daily", expire_seconds=7200, wait_timeout=600) as acquired:
        if not acquired:
            print("⚠️ [SCHEDULER_WARN] Cninfo reports refresh skipped: lock in use")
            return
        result = refresh_disclosures.delay()
        print(f"[Scheduler] Cninfo reports daily queued: task_id={result.id}")


def _rss_last_starts(job_ids: set[str], now: datetime) -> dict[str, datetime]:
    """Keep the hourly polling interval across restarts, including quiet/error polls."""
    from sqlalchemy import func, select

    from app.services.news.scheduler_jobs import (
        AI_CN_BATCH_JOBS,
        AI_US_BATCH_JOBS,
        GLOBAL_RSS_BATCH_JOBS,
    )

    groups = GLOBAL_RSS_BATCH_JOBS + AI_CN_BATCH_JOBS + AI_US_BATCH_JOBS
    names = job_ids.intersection(job_id for job_id, _, _ in groups)
    if not names:
        return {}
    with SessionLocal() as db:
        rows = db.execute(
            select(ETLLog.job_name, func.max(ETLLog.start_time))
            .where(
                ETLLog.job_name.in_(names),
                ETLLog.start_time > now - timedelta(hours=1),
                ETLLog.start_time <= now,
            )
            .group_by(ETLLog.job_name)
        ).all()
    return {
        job_id: stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)
        for job_id, stamp in rows
    }


def _stagger_interval_jobs(window_seconds: int = 600) -> None:
    """把 interval 类 job 的首跑时间打散到启动后的一个窗口内。

    2026-12-06：4G 内存主机上，重启后 ~40 个高频 interval job（新闻采集/
    翻译/摘要/情绪等）首跑齐鸣 + 积压追赶，实测 load 飙到 4.39（2C），
    sshd 都无力完成握手。等距 + 抖动打散后，重启只在窗口内匀速起跑。
    cron 类 job 不受影响（按自身时刻表触发，misfire 已有 300s+coalesce）。
    """
    import random

    raw = scheduler.get_jobs() or []  # 未 start 的 scheduler 返回 None
    jobs = [j for j in raw if isinstance(j.trigger, IntervalTrigger)]
    if not jobs:
        return
    n = len(jobs)
    gap = max(5, window_seconds // n)
    now = datetime.now(UTC)
    try:
        recent = _rss_last_starts({job.id for job in jobs}, now)
    except Exception:
        logging.getLogger(__name__).warning("RSS history unavailable, retaining startup stagger")
        recent = {}
    for i, job in enumerate(jobs):
        jitter = random.uniform(0, min(30, gap))
        due = now + timedelta(seconds=i * gap + jitter)
        if job.id in recent:
            # Preserve the original delay on every restart, never restart the clock at boot.
            due = max(due, recent[job.id] + job.trigger.interval + timedelta(seconds=jitter))
        job.modify(next_run_time=due)
    logging.getLogger(__name__).info(
        "[stagger] %d 个 interval job 首跑已打散至启动后 %ds 窗口", n, window_seconds
    )


def _reddit_scheduled() -> bool:
    import os

    # Use the same runtime inputs as RedditCrawler. Never try anonymous access.
    return os.getenv("REDDIT_SCHEDULER_ENABLED", "true").strip().lower() in {
        "1", "true", "yes", "on",
    } and all(os.getenv(key, "").strip() for key in ("REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET"))


def init_scheduler():
    """Initialize and start the background scheduler.

    Registers cron jobs:
      - US ETL at 05:00 daily (Beijing time = 17:00 ET, post-market)
      - US ETF discovery weekly Sunday 01:00
      - US stock discovery weekly Sunday 02:00
      - US historical backfill every hour
      - US indicator calculation at 05:30 daily (US market only)
      - A-share ETF ETL at 15:30 daily
      - A-share ETF holdings at 07:00 daily
      - A-share stock ETL at 16:00 daily
      - A-share stock fundamental at 16:30 daily
      - A-share stock discovery weekly Monday 01:00
      - A-share stock financials weekly Monday 02:00
      - A-share adj_factor full-history backfill weekly Sunday 03:30
      - Indicator calculation at 08:00 daily (A-share market only)
      - A-share indicator fallback at 17:00 daily (covers ETF + STOCK
        even when one of the two daily-bar ETLs was delayed)
      - Score calculation at 08:30 daily
      - Weekly pool reports on Sunday at 22:00
      - ETF market scan on Sunday at 01:40 (2026-12-06 错峰：避开 01:00 备份与 03:30 adj_factor)
      - Signal generation at 09:00 daily
      - Paper trade auto at 09:30 daily (waits for signal generation)
      - Crypto ETL at 08:05 daily (00:05 UTC, post-UTC-midnight)
      - Crypto indicator calculation at 08:30 daily
      - Futures daily ETL at 16:30 daily
      - Futures contract refresh on day-1 at 03:00 monthly
      - Research reports daily ETL at 18:00 daily
      - Research report LLM summarization every 2 hours
    """
    # Clean up any ETL jobs that were killed during a previous deployment
    # before starting today's schedule.
    try:
        cleaned = cleanup_stuck_etl_jobs()
        if cleaned:
            print(f"[Scheduler] Cleaned up {cleaned} stuck ETL job(s) on startup")
    except Exception:
        logging.getLogger(__name__).exception("Startup stuck-ETL cleanup failed; continuing anyway")
    scheduler.add_job(
        run_us_etl,
        trigger=CronTrigger(hour=5, minute=0, timezone="Asia/Shanghai"),
        id="us_daily_etl",
        name="美股日终采集",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_us_historical_backfill,
        trigger=CronTrigger(hour="*", minute=0, timezone="Asia/Shanghai"),
        id="us_historical_backfill",
        name="美股历史数据回填",
        replace_existing=True,
        max_instances=1,
    )
    # 2026-07-19：磁盘监控（/data + /），每整点检查一次。
    # 阈值：80% warn / 95% error（基于 /data resize2fs 后 118GB）。
    # 没有 Prometheus / Grafana，靠 docker logs backend 检索；下次接监控时
    # 把 check_disk_usage() 的返回值直接吐到 metric 文件即可。
    scheduler.add_job(
        check_disk_usage,
        trigger=CronTrigger(hour="*", minute=15, timezone="Asia/Shanghai"),
        id="disk_usage_check",
        name="/data 与 / 磁盘使用率检查",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_us_indicator_calculation,
        trigger=CronTrigger(hour=5, minute=30, timezone="Asia/Shanghai"),
        id="us_indicator_calculation",
        name="美股指标批量计算",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_a_share_etl,
        trigger=CronTrigger(hour=15, minute=30, timezone="Asia/Shanghai"),
        id="a_share_daily_etl",
        name="A股ETF日终采集",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_indicator_calculation,
        trigger=CronTrigger(hour=8, minute=0, timezone="Asia/Shanghai"),
        id="indicator_calculation",
        name="指标批量计算",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_close_reconciliation,
        trigger=CronTrigger(hour=16, minute=40, timezone="Asia/Shanghai"),
        id="a_share_close_reconciliation",
        name="收盘行情覆盖率检查及补采",
        replace_existing=True,
        max_instances=1,
    )
    # ── A-Share Indicator Fallback (17:00 Asia/Shanghai) ──
    # Defensive second pass: by 17:00 the ETF ETL (15:30) and STOCK
    # ETL (16:00) have both finished (with their internal
    # ``run_with_retry`` exhausted), so re-running the indicator calc
    # here guarantees the etf_indicator table for the current trade
    # date contains both ETF + STOCK rows even if the 08:00 run fired
    # before one of the two ETLs landed. Idempotent UPSERT, so a
    # no-op re-run is cheap.
    scheduler.add_job(
        run_a_share_indicator_fallback,
        trigger=CronTrigger(hour=17, minute=0, timezone="Asia/Shanghai"),
        id="a_share_indicator_fallback",
        name="A股指标17点兜底补算",
        replace_existing=True,
        max_instances=1,
    )
    # Re-score the new close after the indicator worker's completion marker.
    scheduler.add_job(
        run_score_calculation,
        kwargs={"require_close": True},
        trigger=CronTrigger(hour=19, minute=0, timezone="Asia/Shanghai"),
        id="close_score_calculation",
        name="收盘指标完成后刷新评分",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_score_calculation,
        kwargs={"require_close": True},
        trigger=CronTrigger(hour=8, minute=30, timezone="Asia/Shanghai"),
        id="score_calculation",
        name="评分日终计算",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_report_delivery,
        trigger=CronTrigger(minute="*/5", timezone="Asia/Shanghai"),
        id="report_delivery", name="研报通知投递恢复", replace_existing=True, max_instances=1,
    )
    scheduler.add_job(
        run_monthly_opportunity_radar,
        trigger=CronTrigger(day=1, hour=9, minute=15, timezone="Asia/Shanghai"),
        id="monthly_opportunity_radar", name="中国企业全球商业机会雷达月报",
        replace_existing=True, max_instances=1,
    )
    scheduler.add_job(
        run_quarterly_opportunity_radar,
        trigger=CronTrigger(month="1,4,7,10", day=1, hour=10, minute=15, timezone="Asia/Shanghai"),
        id="quarterly_opportunity_radar", name="中国企业全球商业机会雷达季报",
        replace_existing=True, max_instances=1,
    )
    scheduler.add_job(
        run_research_notebooks,
        trigger=CronTrigger(day_of_week="sun", hour=9, minute=55, timezone="Asia/Shanghai"),
        id="research_notebooks", name="跨领域研究手记",
        replace_existing=True, max_instances=1,
    )
    scheduler.add_job(
        run_weekly_opportunity_radar,
        trigger=CronTrigger(day_of_week="sun", hour=7, minute=45, timezone="Asia/Shanghai"),
        id="weekly_opportunity_radar",
        name="中国企业全球商业机会雷达周报",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_weekly_pool_reports,
        trigger=CronTrigger(day_of_week="sun", hour=22, minute=0, timezone="Asia/Shanghai"),
        id="weekly_pool_reports",
        name="池周报生成",
        replace_existing=True,
        max_instances=1,
    )
    # 每日 AI 综合研报（Daily Digest，B4）：06:30 收口
    # [前一日 06:30, 当日 06:30) 数据窗口，全局 job_defaults 已含
    # misfire_grace_time=300 + coalesce，无需重复声明。
    scheduler.add_job(
        run_research_reminders,
        trigger=CronTrigger(hour=8, minute=15, timezone="Asia/Shanghai"),
        id="research_reminders", name="研究核对提醒", replace_existing=True, max_instances=1,
    )
    scheduler.add_job(
        run_daily_digest,
        trigger=CronTrigger(hour=6, minute=30, timezone="Asia/Shanghai"),
        id="daily_digest",
        name="每日AI综合研报",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_us_etf_discovery,
        trigger=CronTrigger(day_of_week="sun", hour=1, minute=0, timezone="Asia/Shanghai"),
        id="us_etf_discovery",
        name="美股ETF发现",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_us_stock_discovery,
        trigger=CronTrigger(day_of_week="sun", hour=2, minute=0, timezone="Asia/Shanghai"),
        id="us_stock_discovery",
        name="美股个股发现",
        replace_existing=True,
        max_instances=1,
    )

    scheduler.add_job(
        run_atlas_depth_review,
        trigger=CronTrigger(hour="1-5,11,14,21,23", minute=37, timezone="Asia/Shanghai"),
        id="atlas_depth_review", name="公司百科 · 原件分批复算",
        replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=120,
    )
    scheduler.add_job(
        run_atlas_cn_business,
        trigger=CronTrigger(day_of_week="mon", hour=1, minute=47, timezone="Asia/Shanghai"),
        id="atlas_cn_business", name="公司百科 · 沪深主营资料",
        replace_existing=True, max_instances=1,
    )
    scheduler.add_job(
        run_us_stock_enrichment,
        trigger=CronTrigger(hour=2, minute=30, timezone="Asia/Shanghai"),
        id="us_stock_enrichment",
        name="美股个股元数据补全",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_etf_scan,
        trigger=CronTrigger(day_of_week="sun", hour=1, minute=40, timezone="Asia/Shanghai"),
        id="etf_market_scan",
        name="全市场ETF扫描",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_signal_generation,
        kwargs={"require_close": True},
        trigger=CronTrigger(hour=9, minute=0, timezone="Asia/Shanghai"),
        id="signal_generation",
        name="交易信号生成",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_crypto_etl,
        trigger=CronTrigger(hour=8, minute=5, timezone="Asia/Shanghai"),
        id="crypto_daily_etl",
        name="加密货币日终采集",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_crypto_indicator_calculation,
        trigger=CronTrigger(hour=8, minute=30, timezone="Asia/Shanghai"),
        id="crypto_indicator_calculation",
        name="加密货币指标计算",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_etf_metadata_enrichment,
        trigger=CronTrigger(day_of_week="sun", hour=4, minute=0, timezone="Asia/Shanghai"),
        id="etf_metadata_enrichment",
        name="ETF元数据补全",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_etf_holdings,
        trigger=CronTrigger(hour=7, minute=0, timezone="Asia/Shanghai"),
        id="etf_holdings",
        name="A股ETF前十大持仓采集",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_listing_events,
        trigger=CronTrigger(hour=9, minute=30, timezone="Asia/Shanghai"),
        id="listing_events_daily",
        name="上市预告日刷",
        replace_existing=True,
        max_instances=1,
    )
    # ── Cninfo Periodic Reports ──
    scheduler.add_job(
        run_cninfo_reports_daily,
        trigger=CronTrigger(hour="7,17,22", minute=20, timezone="Asia/Shanghai"),
        id="cninfo_reports_daily",
        name="定期报告目录及重点标的正文",
        replace_existing=True,
        max_instances=1,
    )
    # ── Macro Jobs ──
    scheduler.add_job(
        run_china_macro_refresh,
        trigger=CronTrigger(hour=9, minute=30, day_of_week="mon-fri", timezone="Asia/Shanghai"),
        id="china_macro_daily",
        name="中国宏观日刷",
        replace_existing=True,
        max_instances=1,
    )
    # ── Global Market Indices (yfinance + akshare) ──
    # 17:00 Asia/Shanghai: the HKEX closing auction session runs until
    # ~16:10, so a 16:00 run captured pre-final Hang Seng values; and
    # Sina's A-share index daily bars for the current day only appear
    # after ~16:00. Running at 17:00 keeps HK / JP / AU / A-share
    # closes settled. Mon-Fri only — equities are closed on weekends;
    # Saturday / Sunday snapshots from upstream would be Friday's
    # close repeated.
    scheduler.add_job(
        run_global_indices_refresh,
        trigger=CronTrigger(hour=17, minute=0, day_of_week="mon-fri", timezone="Asia/Shanghai"),
        id="global_indices_daily",
        name="全球主要指数日刷",
        replace_existing=True,
        max_instances=1,
    )
    # ── Futures Jobs ──
    scheduler.add_job(
        run_futures_daily,
        trigger=CronTrigger(hour=16, minute=30, timezone="Asia/Shanghai"),
        id="futures_daily_etl",
        name="国内期货日终采集",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_futures_contract_refresh,
        trigger=CronTrigger(day=1, hour=3, minute=0, timezone="Asia/Shanghai"),
        id="futures_contracts_refresh",
        name="国内期货主力合约刷新",
        replace_existing=True,
        max_instances=1,
    )
    # ── Paper Trading Jobs ──
    scheduler.add_job(
        run_paper_trade_market_update,
        trigger=CronTrigger(hour="*", minute=15, timezone="Asia/Shanghai"),
        id="paper_trade_market_update",
        name="模拟仓市值更新",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_paper_trade_auto,
        kwargs={"require_signals": True},
        trigger=CronTrigger(hour="9-11", minute=30, timezone="Asia/Shanghai"),
        id="paper_trade_auto",
        name="模拟仓信号自动交易",
        replace_existing=True,
        max_instances=1,
    )
    # ── A-Share Individual Stock Jobs ──
    scheduler.add_job(
        run_a_share_stock_etl,
        trigger=CronTrigger(hour=16, minute=0, timezone="Asia/Shanghai"),
        id="a_stock_daily_etl",
        name="A股个股日终采集",
        replace_existing=True,
        max_instances=1,
    )

    from app.scheduler_jobs.ashare_archive import register as register_ashare_archive
    from app.scheduler_jobs.metals import run_metal_close

    register_ashare_archive(scheduler)
    scheduler.add_job(
        run_metal_close,
        trigger=CronTrigger(day_of_week="mon-fri", hour=17, minute=17, timezone="Asia/Shanghai"),
        id="shfe_metal_close",
        name="沪铝沪铜月合约与仓单核对",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=120,
    )

    # ── ETF Holdings Quarterly (Phase 9b) ──
    # Three cron jobs in the seasonal disclosure windows (Q1 / mid-year /
    # Q3) that fire a deterministic catch-up refresh of the top-10
    # holdings table.  Complements the daily 07:00 opportunistic
    # ``etf_holdings`` job above.  See
    # ``app.scheduler_jobs.etf_holdings_quarterly`` for details.
    try:
        from app.scheduler_jobs.etf_holdings_quarterly import (
            register as register_etf_holdings_quarterly,
        )

        register_etf_holdings_quarterly(scheduler)
    except ImportError:
        pass
    scheduler.add_job(
        run_a_share_stock_fundamental,
        trigger=CronTrigger(hour=16, minute=30, timezone="Asia/Shanghai"),
        id="a_stock_fundamental_etl",
        name="A股个股估值数据采集",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_a_share_stock_discovery,
        trigger=CronTrigger(day_of_week="mon", hour=1, minute=0, timezone="Asia/Shanghai"),
        id="a_stock_discovery",
        name="A股个股发现",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_a_share_stock_financials,
        trigger=CronTrigger(day_of_week="mon", hour=2, minute=0, timezone="Asia/Shanghai"),
        id="a_stock_financials",
        name="A股个股财报采集",
        replace_existing=True,
        max_instances=1,
    )
    # ── A-Share adj_factor full-history backfill ──
    # Weekly catch-up for dividend/split adjustments. The daily stock ETL
    # only writes the target date; this job refreshes the entire history so
    # older ex-dividend events are correctly reflected.
    scheduler.add_job(
        run_a_share_adj_factor_backfill,
        trigger=CronTrigger(day_of_week="sun", hour=3, minute=30, timezone="Asia/Shanghai"),
        id="a_share_adj_factor_backfill",
        name="A股复权因子全历史回填",
        replace_existing=True,
        max_instances=1,
    )
    from app.services.agent_forum.automation import MINUTES as forum_minutes
    from app.services.agent_forum.automation import tick

    scheduler.add_job(
        tick,
        trigger=CronTrigger(minute=",".join(map(str, forum_minutes)), timezone="Asia/Shanghai"),
        id="forum_auto_discussion",
        name="AI 圆桌 · 订阅本人启用后运行",
        replace_existing=True,
        coalesce=True,
        misfire_grace_time=90,
        max_instances=1,
    )
    scheduler.add_job(
        run_us_profile_rotation,
        trigger=CronTrigger(day_of_week="mon-fri", hour=18, minute=12, timezone="America/New_York"),
        id="us_profile_rotation", name="美股市值与股本 · 已核验普通股轮转",
        replace_existing=True, coalesce=True, max_instances=1, misfire_grace_time=180,
    )
    scheduler.add_job(
        run_us_profile_pilot,
        trigger=CronTrigger(day_of_week="mon-fri", hour=17, minute=12, timezone="America/New_York"),
        id="us_profile_pilot", name="美股市值与股本 · 四只普通股快照",
        replace_existing=True, coalesce=True, max_instances=1, misfire_grace_time=180,
    )
    scheduler.add_job(
        run_discovery_weekly,
        trigger=CronTrigger(day_of_week="mon", hour=7, minute=45, timezone="Asia/Shanghai"),
        id="discovery_editions_weekly", name="选股专题 · 双市场周刊",
        replace_existing=True, coalesce=True, max_instances=1, misfire_grace_time=900,
    )
    scheduler.add_job(
        run_product_updates,
        trigger=CronTrigger(day_of_week="fri", hour="18-23", minute="*/5", timezone="Asia/Shanghai"),
        id="product_updates_weekly", name="平台功能更新 · 周五投递窗口",
        replace_existing=True, coalesce=True, max_instances=1, misfire_grace_time=120,
    )
    # ── Research Reports ──
    from app.data.pipelines.sellside_recent import run as collect_sellside_recent

    scheduler.add_job(
        collect_sellside_recent,
        trigger=CronTrigger(hour="6,17", minute=10, timezone="Asia/Shanghai"),
        id="sellside_recent",
        name="券商研报近两日目录",
        coalesce=True, replace_existing=True, max_instances=1,
    )
    scheduler.add_job(
        run_research_reports_daily,
        trigger=CronTrigger(hour=18, minute=0, timezone="Asia/Shanghai"),
        id="research_reports_daily",
        name="A股研报日抓取",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_summarize_pending_reports,
        trigger=IntervalTrigger(hours=2),
        id="research_summarize",
        name="研报 LLM 摘要补齐",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    # ── Macro (FRED) — daily after FRED publishes (~15:00 ET)
    try:
        from app.core.redis_client import redis_lock
        from app.services.news.scheduler_jobs import run_fred_refresh

        def _fred_wrapper():
            with redis_lock("fred_macro_daily", expire_seconds=1800) as acquired:
                if not acquired:
                    print("⚠️ [SCHEDULER_WARN] FRED refresh skipped: lock in use")
                    return
                run_fred_refresh()

        # 15:00 ET ≈ 03:00 Beijing time next day (EDT) / 04:00 (EST).
        # day_of_week='mon-fri' — FRED doesn't publish on weekends.
        scheduler.add_job(
            _fred_wrapper,
            trigger=CronTrigger(hour=3, minute=0, day_of_week="mon-fri", timezone="Asia/Shanghai"),
            id="fred_macro_daily",
            name="FRED 美国宏观日刷",
            replace_existing=True,
            max_instances=1,
        )
    except ImportError:
        pass

    # ── News / Sentiment Jobs ──
    # A-share RSS feeds (every 5 minutes)
    # NOTE: xinhua RSS endpoints are currently 404; disabled to avoid log spam.
    try:
        from app.services.news.scheduler_jobs import (
            run_arxiv_qfin_crawl,
            run_bankofengland_crawl,
            run_bbc_business_crawl,
            run_caixin_crawl,
            run_chinanews_finance_crawl,
            run_cls_crawl,
            run_cnbc_crawl,
            run_cninfo_crawl,
            run_coindesk_crawl,
            run_cointelegraph_crawl,
            run_decrypt_crawl,
            run_ecb_crawl,
            run_federal_reserve_crawl,
            run_ft_crawl,
            run_huxiu_crawl,
            run_investing_crawl,
            run_jiemian_crawl,
            run_kr36_crawl,
            run_marketwatch_crawl,
            run_reddit_crawl,
            run_sec_edgar_crawl,
            run_seekingalpha_crawl,
            run_sina_crawl,
            run_stats_gov_crawl,
            run_wallstreetcn_crawl,
            run_wechat_zeping_crawl,
            run_yahoo_crawl,
            run_zerohedge_crawl,
        )

        scheduler.add_job(
            run_cninfo_crawl,
            trigger=IntervalTrigger(minutes=10),
            id="news_cninfo_10m",
            name="巨潮公告",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_sina_crawl,
            trigger=IntervalTrigger(minutes=5),
            id="news_sina_5m",
            name="新浪财经",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_wechat_zeping_crawl,
            trigger=IntervalTrigger(minutes=15),
            id="news_wechat_zeping_15m",
            name="微信公众号 (wewe-rss)",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_yahoo_crawl,
            trigger=IntervalTrigger(minutes=5),
            id="news_yahoo_5m",
            name="Yahoo Finance RSS",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_cnbc_crawl,
            trigger=IntervalTrigger(minutes=5),
            id="news_cnbc_5m",
            name="CNBC RSS",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_sec_edgar_crawl,
            trigger=IntervalTrigger(minutes=30),
            id="news_sec_edgar_30m",
            name="SEC EDGAR 公告",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        if _reddit_scheduled():
            scheduler.add_job(
                run_reddit_crawl,
                trigger=IntervalTrigger(minutes=5),
                id="news_reddit_5m",
                name="Reddit 散户讨论",
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )
        else:
            logging.getLogger(__name__).info("Reddit poll disabled or OAuth credentials missing")
        scheduler.add_job(
            run_coindesk_crawl,
            trigger=IntervalTrigger(minutes=5),
            id="news_coindesk_5m",
            name="CoinDesk RSS",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_cointelegraph_crawl,
            trigger=IntervalTrigger(minutes=5),
            id="news_cointelegraph_5m",
            name="Cointelegraph RSS",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        # New Chinese news sources (added 2026-07-18)
        scheduler.add_job(
            run_wallstreetcn_crawl,
            trigger=IntervalTrigger(minutes=5),
            id="news_wallstreetcn_5m",
            name="华尔街见闻 7x24",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_kr36_crawl,
            trigger=IntervalTrigger(minutes=10),
            id="news_36kr_10m",
            name="36氪快讯",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_huxiu_crawl,
            trigger=IntervalTrigger(minutes=10),
            id="news_huxiu_10m",
            name="虎嗅 RSS",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_jiemian_crawl,
            trigger=IntervalTrigger(minutes=10),
            id="news_jiemian_10m",
            name="界面新闻 RSS",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_caixin_crawl,
            trigger=IntervalTrigger(minutes=10),
            id="news_caixin_10m",
            name="财新最新文章",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        from app.services.news.press_jobs import (
            ISD_JOB,
            NEA_JOB,
            PRESS_JOB,
            poll_institution,
            poll_intake,
            poll_isd,
            poll_nea,
            poll_papers,
        )

        scheduler.add_job(
            poll_nea, trigger=CronTrigger(hour="*/2", minute=48, second=18, timezone="Asia/Shanghai"),
            id=NEA_JOB, name="国家能源局官网原文核对", replace_existing=True,
            max_instances=1, coalesce=True, misfire_grace_time=90,
        )

        scheduler.add_job(
            poll_isd, trigger=CronTrigger(minute="04,34", second=36, timezone="Asia/Shanghai"),
            id=ISD_JOB, name="香港特区政府新闻公报原文核对", replace_existing=True,
            max_instances=1, coalesce=True, misfire_grace_time=60,
        )
        for source, minute, label in (
            ("cn_cas_yx", 17, "中国科学院院所动态"),
            ("cn_cas_office", 27, "中国科学院办公厅原文"),
            ("cn_tj_gov", 37, "天津政务网部门与各区动态"),
            ("uk_gov_news", 47, "英国政府新闻稿原文核对"),
            ("cn_zyshgzb", 41, "中央社会工作部原文"),
        ):
            scheduler.add_job(
                poll_institution, args=[source],
                trigger=CronTrigger(hour="1,7,13,19", minute=minute, second=10, timezone="Asia/Shanghai"),
                id=f"news_{source}_6h", name=label, replace_existing=True,
                max_instances=1, coalesce=True, misfire_grace_time=90,
            )
        from app.services.news.press_queue import JOB as PRESS_INTAKE_JOB

        scheduler.add_job(
            poll_intake, trigger=CronTrigger(minute="12,32,52", second=24, timezone="Asia/Shanghai"),
            id=PRESS_INTAKE_JOB, name="全国稿源分站并行初核", replace_existing=True,
            max_instances=1, coalesce=True, misfire_grace_time=90,
        )
        scheduler.add_job(
            poll_papers, trigger=CronTrigger(hour="7,9,10,12,14,16,17,18,20", minute=37, second=24, timezone="Asia/Shanghai"),
            id=PRESS_JOB, name="中央、地方媒体与党报当期抽查", replace_existing=True,
            max_instances=1, coalesce=True, misfire_grace_time=120,
        )
        scheduler.add_job(
            run_chinanews_finance_crawl,
            trigger=IntervalTrigger(minutes=15),
            id="news_chinanews_finance_15m",
            name="中新网财经",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_stats_gov_crawl,
            trigger=IntervalTrigger(minutes=30),
            id="news_stats_gov_30m",
            name="国家统计局数据发布",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        # International & official sources (added 2026-07-21)
        scheduler.add_job(
            run_cls_crawl,
            trigger=IntervalTrigger(minutes=5),
            id="news_cls_5m",
            name="财联社电报",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_marketwatch_crawl,
            trigger=IntervalTrigger(minutes=10),
            id="news_marketwatch_10m",
            name="MarketWatch RSS",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_zerohedge_crawl,
            trigger=IntervalTrigger(minutes=15),
            id="news_zerohedge_15m",
            name="ZeroHedge RSS",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_seekingalpha_crawl,
            trigger=IntervalTrigger(minutes=10),
            id="news_seekingalpha_10m",
            name="Seeking Alpha RSS",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_ft_crawl,
            trigger=IntervalTrigger(minutes=15),
            id="news_ft_15m",
            name="Financial Times RSS",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_investing_crawl,
            trigger=IntervalTrigger(minutes=15),
            id="news_investing_15m",
            name="Investing.com RSS",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_decrypt_crawl,
            trigger=IntervalTrigger(minutes=15),
            id="news_decrypt_15m",
            name="Decrypt RSS",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_federal_reserve_crawl,
            trigger=IntervalTrigger(minutes=60, jitter=600),
            id="news_federal_reserve_60m",
            name="美联储新闻稿",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_ecb_crawl,
            trigger=IntervalTrigger(minutes=60, jitter=600),
            id="news_ecb_60m",
            name="欧洲央行新闻稿",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_bankofengland_crawl,
            trigger=IntervalTrigger(minutes=60, jitter=600),
            id="news_bankofengland_60m",
            name="英格兰银行新闻",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_bbc_business_crawl,
            trigger=IntervalTrigger(minutes=15),
            id="news_bbc_business_15m",
            name="BBC 商业 RSS",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_arxiv_qfin_crawl,
            trigger=IntervalTrigger(minutes=360),
            id="news_arxiv_qfin_360m",
            name="arXiv 量化金融",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
    except ImportError:
        pass

    # Xueqiu (every 5 minutes; needs XUEQIU_COOKIE env)
    try:
        from app.services.news.scheduler_xueqiu_sync import run_xueqiu_crawl_sync

        scheduler.add_job(
            run_xueqiu_crawl_sync,
            trigger=IntervalTrigger(minutes=5),
            id="news_xueqiu_5m",
            name="雪球 散户讨论",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
    except ImportError:
        pass

    import os

    if os.getenv("NEWS_READING_WATCH") == "1":
        from app.services.news.reading_watch import run as review_news_reading

        scheduler.add_job(
            review_news_reading, trigger=CronTrigger(minute="8,28,48", second=15, timezone="Asia/Shanghai"),
            id="news_reading_review", name="资讯正文验收与历史复核", replace_existing=True,
            max_instances=1, coalesce=True, misfire_grace_time=120,
        )

    # News full content fetcher (runs after xueqiu crawler, every 10 minutes)
    try:
        from app.services.news.scheduler_fetch_full_content import run_scheduled_fetch

        scheduler.add_job(
            run_scheduled_fetch,
            trigger=IntervalTrigger(minutes=10),
            id="news_full_content_10m",
            name="资讯全文抓取",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
    except ImportError:
        pass

    # Independent blog / Substack sources (added 2026-07-27): curated
    # single-author / small-team analysis — Wolf Street, Calculated
    # Risk, Ritholtz, Net Interest, Doomberg, Noahpinion, … The job
    # functions are generated in ``scheduler_jobs.INDEPENDENT_RSS_JOBS``.
    try:
        from app.services.news import scheduler_jobs as _news_jobs

        for job_id, label, minutes, _path in _news_jobs.INDEPENDENT_RSS_JOBS:
            fn = getattr(
                _news_jobs,
                f"run_{job_id.removeprefix('news_').rsplit('_', 1)[0]}_crawl",
            )
            scheduler.add_job(
                fn,
                trigger=IntervalTrigger(minutes=minutes),
                id=job_id,
                name=label,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )

        # wechat2rss public-mirror batches (2026-07-27) — generated in
        # ``scheduler_jobs.WECHAT2RSS_BATCH_JOBS``, all hourly.
        for job_id, label, batch in _news_jobs.WECHAT2RSS_BATCH_JOBS:
            fn = getattr(_news_jobs, f"run_wechat2rss_{batch}_crawl")
            scheduler.add_job(
                fn,
                trigger=IntervalTrigger(minutes=60, jitter=600),
                id=job_id,
                name=label,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )

        # wechat2rss second-wave batches (2026-07-28) — generated in
        # ``scheduler_jobs.WECHAT2B_BATCH_JOBS``, all hourly.
        for job_id, label, batch in _news_jobs.WECHAT2B_BATCH_JOBS:
            fn = getattr(_news_jobs, f"run_wechat2b_{batch}_crawl")
            scheduler.add_job(
                fn,
                trigger=IntervalTrigger(minutes=60, jitter=600),
                id=job_id,
                name=label,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )

        # wechat2rss third-wave batches (2026-07-29) — generated in
        # ``scheduler_jobs.WECHAT3_BATCH_JOBS``, all hourly. jitter
        # spreads the three jobs away from the waves 1/2 ticks.
        for job_id, label, batch in _news_jobs.WECHAT3_BATCH_JOBS:
            fn = getattr(_news_jobs, f"run_wechat3_{batch}_crawl")
            scheduler.add_job(
                fn,
                trigger=IntervalTrigger(minutes=60, jitter=600),
                id=job_id,
                name=label,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )

        # Global English indie batches (2026-07-28) — 104 independent
        # English blogs / newsletters / research outlets, batches o-x,
        # generated in ``scheduler_jobs.GLOBAL_INDIE_BATCH_JOBS``, all hourly.
        for job_id, label, batch in _news_jobs.GLOBAL_INDIE_BATCH_JOBS:
            fn = getattr(_news_jobs, f"run_global_indie_{batch}_crawl")
            scheduler.add_job(
                fn,
                trigger=IntervalTrigger(minutes=60, jitter=600),
                id=job_id,
                name=label,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )

        # Chinese podcast batches (2026-07-29) — 40 verified Chinese
        # podcasts, batches a-d, generated in
        # ``scheduler_jobs.ZH_MULTI_BATCH_JOBS``, all hourly.
        for job_id, label, batch in _news_jobs.ZH_MULTI_BATCH_JOBS:
            fn = getattr(_news_jobs, f"run_zh_multi_{batch}_crawl")
            scheduler.add_job(
                fn,
                trigger=IntervalTrigger(minutes=60, jitter=600),
                id=job_id,
                name=label,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )

        # Chinese blog batches (2026-07-30) — 38 verified Chinese blogs
        # / commentary sites / community feeds, batches a-d, generated
        # in ``scheduler_jobs.ZH_BLOG_BATCH_JOBS``, all hourly.
        for job_id, label, batch in _news_jobs.ZH_BLOG_BATCH_JOBS:
            fn = getattr(_news_jobs, f"run_zh_blog_{batch}_crawl")
            scheduler.add_job(
                fn,
                trigger=IntervalTrigger(minutes=60, jitter=600),
                id=job_id,
                name=label,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )

        # Independent non-WeChat batches (2026-07-28) — blogs /
        # newsletters / podcasts, generated in
        # ``scheduler_jobs.INDEPENDENT_BATCH_JOBS``, all hourly.
        for job_id, label, batch in _news_jobs.INDEPENDENT_BATCH_JOBS:
            fn = getattr(_news_jobs, f"run_independent_{batch}_crawl")
            scheduler.add_job(
                fn,
                trigger=IntervalTrigger(minutes=60, jitter=600),
                id=job_id,
                name=label,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )

        # Global multi-language RSS batches (2026-07-28) — ja/de/fr/
        # ko/es publications + English central-bank / think-tank /
        # engineering blogs + Chinese industry press, generated in
        # ``scheduler_jobs.GLOBAL_RSS_BATCH_JOBS``, all hourly.
        scheduler.add_job(
            _news_jobs.run_news_discovery,
            trigger=CronTrigger(minute="4,14,24,34,44,54", timezone="Asia/Shanghai"),
            id="news_discovery_10m", name="全球观察 · 分组订阅原题",
            replace_existing=True, max_instances=1, coalesce=True,
        )
        for job_id, label, batch in _news_jobs.GLOBAL_RSS_BATCH_JOBS:
            fn = getattr(_news_jobs, f"run_global_rss_{batch}_crawl")
            scheduler.add_job(
                fn,
                trigger=IntervalTrigger(minutes=60, jitter=600),
                id=job_id,
                name=label,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )

        # Asia-focused English RSS batches (2026-07-28) — Asian
        # English financial media + international section feeds +
        # industry verticals + investor blogs, generated in
        # ``scheduler_jobs.ASIA_EN_BATCH_JOBS`` (re-exported from
        # ``sources/asia_en_batch.py``), all hourly.
        for job_id, label, batch in _news_jobs.ASIA_EN_BATCH_JOBS:
            fn = getattr(_news_jobs, f"run_asia_en_{batch}_crawl")
            scheduler.add_job(
                fn,
                trigger=IntervalTrigger(minutes=60, jitter=600),
                id=job_id,
                name=label,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )

        # English finance batches (2026-08-02) — 57 verified English
        # finance media / macro blogs / official feeds, generated in
        # ``scheduler_jobs.EN_FIN_BATCH_JOBS``, all hourly.
        for job_id, label, batch in _news_jobs.EN_FIN_BATCH_JOBS:
            fn = getattr(_news_jobs, f"run_en_fin_{batch}_crawl")
            scheduler.add_job(
                fn,
                trigger=IntervalTrigger(minutes=60, jitter=600),
                id=job_id,
                name=label,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )

        # AI 产业链批次 (2026-08-04) — 中文 37 + 英文 99 个实测验证
        # feeds（中美 AI 模型/应用/上游半导体/自媒体/播客），生成于
        # ``scheduler_jobs.AI_CN_BATCH_JOBS`` / ``AI_US_BATCH_JOBS``，
        # 全部每小时。候选与排重证据见
        # ``docs/dev-notes/ai-chain-sources/`` 五份搜罗报告。
        for job_id, label, batch in _news_jobs.AI_CN_BATCH_JOBS:
            fn = getattr(_news_jobs, f"run_ai_cn_{batch}_crawl")
            scheduler.add_job(
                fn,
                trigger=IntervalTrigger(minutes=60, jitter=600),
                id=job_id,
                name=label,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )
        for job_id, label, batch in _news_jobs.AI_US_BATCH_JOBS:
            fn = getattr(_news_jobs, f"run_ai_us_{batch}_crawl")
            scheduler.add_job(
                fn,
                trigger=IntervalTrigger(minutes=60, jitter=600),
                id=job_id,
                name=label,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )

        # Official institution + industry vertical batches (2026-08-02)
        # — 56 verified central-bank / regulator / think-tank /
        # industry-trade feeds, generated in
        # ``scheduler_jobs.OFFICIAL_BATCH_JOBS``, all hourly.
        for job_id, label, batch in _news_jobs.OFFICIAL_BATCH_JOBS:
            fn = getattr(_news_jobs, f"run_official_{batch}_crawl")
            scheduler.add_job(
                fn,
                trigger=IntervalTrigger(minutes=60, jitter=600),
                id=job_id,
                name=label,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )

        # Chinese media / Asia / crypto increment batches (2026-08-02)
        # — 58 verified HK/TW/JP/KR/SEA media + crypto feeds, generated
        # in ``scheduler_jobs.ZH_MEDIA_BATCH_JOBS``, all hourly.
        for job_id, label, batch in _news_jobs.ZH_MEDIA_BATCH_JOBS:
            fn = getattr(_news_jobs, f"run_zh_media_{batch}_crawl")
            scheduler.add_job(
                fn,
                trigger=IntervalTrigger(minutes=60, jitter=600),
                id=job_id,
                name=label,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )

        # Investment education batches (2026-08-02) — 17 curated
        # knowledge/explainer feeds, generated in
        # ``scheduler_jobs.EDU_BATCH_JOBS``, all hourly.
        for job_id, label, batch in _news_jobs.EDU_BATCH_JOBS:
            fn = getattr(_news_jobs, f"run_edu_{batch}_crawl")
            scheduler.add_job(
                fn,
                trigger=IntervalTrigger(minutes=60, jitter=600),
                id=job_id,
                name=label,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )
    except ImportError:
        pass

    # News auto translation (2026-07-26): drain non-Chinese articles that
    # still lack a Chinese title/body translation; also backfills older
    # rows newest-first. The ingest-time pass in ``_write_to_db`` handles
    # fresh articles inline; this job is the safety net.
    try:
        from app.services.news.batch_translation import enabled as batch_translation_enabled
        from app.services.news.scheduler_jobs import (
            run_multilingual_translation,
            run_translate_pending_job,
        )

        multilingual = batch_translation_enabled()
        scheduler.add_job(
            run_multilingual_translation if multilingual else run_translate_pending_job,
            trigger=CronTrigger(second=37) if multilingual else IntervalTrigger(minutes=10),
            id="news_translate_multilingual_1m" if multilingual else "news_translate_10m",
            name="资讯自动翻译",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
    except ImportError:
        pass

    # News AI one-sentence summary (方向 D, 2026-07-29): drain
    # ≥3-importance articles that still lack ``summary_zh``, highest
    # importance / newest first. Jittered so it does not fire in
    # lockstep with ``news_translate_10m``.
    try:
        from app.services.llm import trial as news_plan
        from app.services.news.scheduler_jobs import run_summarize_pending_job

        # Preserve the historical job ID and a single owner across releases.
        summary_trigger = (
            CronTrigger(minute="*/3", second=23, timezone="Asia/Shanghai",
                        start_date=datetime.now(UTC) + timedelta(minutes=1))
            if news_plan.spaced_news() else IntervalTrigger(minutes=10, jitter=60)
        )
        scheduler.add_job(
            run_summarize_pending_job,
            trigger=summary_trigger,
            id="news_summarize_10m",
            name="资讯AI摘要",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
    except ImportError:
        pass

    # News retry-counter self-heal (2026-08-17): the full-content and
    # summary drains exclude rows whose attempts hit the cap; this daily
    # job zeroes the capped counters so rows evicted by a transient
    # outage window (Jina 402, LLM 429 storm) re-enter the pool on their
    # own — no manual UPDATE like the 2026-08-02 translation reset.
    try:
        from app.services.news.scheduler_jobs import run_news_attempts_reset_job

        scheduler.add_job(
            run_news_attempts_reset_job,
            trigger=CronTrigger(hour=3, minute=45, timezone="Asia/Shanghai"),
            id="news_attempts_daily_reset",
            name="资讯重试计数每日回零",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
    except ImportError:
        pass

    # LLM sentiment pipeline (Agent E)
    try:
        from app.services.news.sentiment.scheduler_sentiment import init_sentiment_jobs

        init_sentiment_jobs(scheduler)
    except ImportError:
        pass

    # ── SEC EDGAR (Phase 6) ── weekly Saturday 06:00 UTC
    scheduler.add_job(
        run_sec_edgar_daily,
        trigger=CronTrigger(day_of_week="sat", hour=6, minute=0, timezone="UTC"),
        id="sec_edgar_daily",
        name="SEC EDGAR 周报采集",
        replace_existing=True,
        max_instances=1,
    )
    # ── Microstructure (Phase 7) ── daily 19:30 Asia/Shanghai
    # Moved from 18:30: the margin sub-task pulls SSE margin detail
    # (stock_margin_detail_sse) for the current trade date, which the
    # exchange only publishes in the evening (not reliably before
    # ~19:00). LHB / HSGT are available earlier, so the later slot is
    # safe for all four sub-tasks.
    scheduler.add_job(
        run_microstructure_daily,
        trigger=CronTrigger(hour=19, minute=30, timezone="Asia/Shanghai"),
        id="microstructure_daily",
        name="A 股微结构数据日刷",
        replace_existing=True,
        max_instances=1,
    )
    # ── Fund Flow (方案 C) ── daily 17:30 Asia/Shanghai
    # A 股盘后 2.5h (留 2h 给 microstructure 19:30 之前完成)
    scheduler.add_job(
        run_previous_etf_shares,
        trigger=CronTrigger(day_of_week="mon-fri", hour=8, minute=45, timezone="Asia/Shanghai"),
        id="etf_shares_previous", name="ETF 前一交易日份额补全",
        replace_existing=True, coalesce=True, max_instances=1, misfire_grace_time=180,
    )
    scheduler.add_job(
        run_fund_flow_daily,
        trigger=CronTrigger(hour=17, minute=30, timezone="Asia/Shanghai"),
        id="fund_flow_daily",
        name="A 股免费资金流日刷",
        replace_existing=True,
        max_instances=1,
    )
    # ── Market Fund Flow (Phase 2.10) ── daily 18:35 Asia/Shanghai
    # 在 fund_flow_daily 之后，利用已落地的 individual_fund_flow
    # 派生 SH/SZ 大盘净流入（不依赖 microstructure_daily）。
    scheduler.add_job(
        run_market_fund_flow_daily,
        trigger=CronTrigger(hour=18, minute=35, timezone="Asia/Shanghai"),
        id="market_fund_flow_daily",
        name="A 股大盘资金流日刷",
        replace_existing=True,
        max_instances=1,
    )
    # ── Search Trends (Phase 9) ── daily 03:00 Asia/Shanghai
    scheduler.add_job(
        run_search_trends_daily,
        trigger=CronTrigger(hour=3, minute=0, timezone="Asia/Shanghai"),
        id="search_trends_daily",
        name="搜索热度日刷",
        replace_existing=True,
        max_instances=1,
    )

    scheduler.add_job(
        _scheduler_heartbeat,
        trigger=IntervalTrigger(minutes=1),
        id="scheduler_heartbeat",
        name="调度器心跳",
        replace_existing=True,
        max_instances=1,
    )
    from app.services.user_activity import purge_expired

    scheduler.add_job(
        purge_expired,
        trigger=CronTrigger(minute=37, timezone="Asia/Shanghai"),
        id="purge_user_activity",
        name="清理过期用户活动样本",
        replace_existing=True,
        max_instances=1,
    )
    # ── Stuck ETL cleanup ── hourly, so a killed job never blocks the
    # next scheduled run for more than an hour.
    scheduler.add_job(
        cleanup_stuck_etl_jobs,
        trigger=CronTrigger(hour="*", minute=45),
        id="cleanup_stuck_etl_jobs",
        name="清理卡死的ETL任务",
        replace_existing=True,
        max_instances=1,
    )
    # ── SW Industry Index Returns ──
    # 20:00 Asia/Shanghai, Mon-Fri: the upstream SW index vendor only
    # publishes during daytime hours, so the old Monday 09:30 pre-open
    # slot could never pick up the latest trade date (production run on
    # 7/20 09:30 succeeded but max(trade_date) stayed at 7/16). A daily
    # evening run guarantees same-day publication lands the same night.
    scheduler.add_job(
        run_sw_industry_index_refresh,
        trigger=CronTrigger(day_of_week="mon-fri", hour=20, minute=0, timezone="Asia/Shanghai"),
        id="sw_industry_index_refresh",
        name="申万一级行业指数回报刷新 (Phase 3)",
        replace_existing=True,
        max_instances=1,
    )
    try:
        activity.attach(scheduler)
    except Exception:
        logging.getLogger(__name__).warning("Scheduler observation unavailable")
    _scheduler_heartbeat()
    scheduler.start()

    # 启动错峰（2026-12-06）：见 _stagger_interval_jobs docstring——重启后
    # 高频 job 不再齐鸣，是 4G 主机防资源崩的第一道闸。best-effort：
    # 错峰失败绝不阻塞调度器启动。
    try:
        _stagger_interval_jobs()
    except Exception:
        logging.getLogger(__name__).exception("[stagger] 启动错峰失败（忽略，按原时刻表运行）")
    print("[Scheduler] Started")


def shutdown_scheduler():
    """Shut down the background scheduler if it is running."""
    if scheduler.running:
        scheduler.shutdown()
        print("[Scheduler] Shutdown")


_SCHEDULER_HEARTBEAT_KEY = "ad_research:scheduler:heartbeat"
_SCHEDULER_JOBS_KEY = "ad_research:scheduler:jobs"
_SCHEDULER_HEARTBEAT_TTL_SECONDS = 180


def _scheduler_heartbeat():
    """Emit a Redis heartbeat and persist the job list for cross-worker visibility.

    APScheduler's BackgroundScheduler is per-process. In a multi-worker
    deployment only the leader worker has jobs registered; this heartbeat
    lets every worker report scheduler liveness and the current schedule.
    """
    try:
        client = get_redis_client()
        now = datetime.now(UTC).isoformat()
        jobs: list[dict[str, Any]] = []
        if scheduler.running:
            for job in scheduler.get_jobs():
                next_run = job.next_run_time
                jobs.append(
                    {
                        "id": job.id,
                        "name": getattr(job, "name", None) or job.id,
                        "next_run_time": next_run.isoformat() if next_run else None,
                    }
                )
        client.setex(
            _SCHEDULER_HEARTBEAT_KEY,
            _SCHEDULER_HEARTBEAT_TTL_SECONDS,
            now,
        )
        if jobs:
            client.setex(
                _SCHEDULER_JOBS_KEY,
                _SCHEDULER_HEARTBEAT_TTL_SECONDS,
                json.dumps(jobs),
            )
            try:
                activity.flush(client)
            except Exception:
                logging.getLogger(__name__).warning("Scheduler activity sample dropped")
    except Exception:
        logging.getLogger(__name__).exception("Scheduler heartbeat failed")


def is_scheduler_running() -> bool:
    """Return True if the scheduler leader is alive.

    Uses a Redis heartbeat so non-leader workers can report the same state
    as the worker actually running the jobs.
    """
    if scheduler.running:
        return True
    try:
        client = get_redis_client()
        return client.exists(_SCHEDULER_HEARTBEAT_KEY) > 0
    except Exception:  # pragma: no cover - defensive
        return False


def get_scheduler_jobs() -> list[dict[str, Any]]:
    """Introspect scheduled jobs, falling back to the leader's Redis snapshot.

    Returns a JSON-safe list of job metadata. Safe to call even when the
    local scheduler has not been started.
    """
    try:
        client = get_redis_client()
        payload = client.get(_SCHEDULER_JOBS_KEY)
        if payload:
            return json.loads(payload)
    except Exception:
        logging.getLogger(__name__).exception("Failed to load scheduler jobs from Redis")

    if not scheduler.running:
        return []
    out: list[dict[str, Any]] = []
    try:
        for job in scheduler.get_jobs():
            next_run = job.next_run_time
            out.append(
                {
                    "id": job.id,
                    "name": getattr(job, "name", None) or job.id,
                    "next_run_time": next_run.isoformat() if next_run else None,
                }
            )
    except Exception:  # pragma: no cover - defensive
        return out
    return out
