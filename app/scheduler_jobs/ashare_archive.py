"""Run at most one queued A-share archive slice per quiet-window tick."""

import logging
from datetime import datetime, timedelta
from shutil import disk_usage
from zoneinfo import ZoneInfo

from apscheduler.triggers.cron import CronTrigger

from app.core import indicator_reservation
from app.core.redis_client import get_redis_client, redis_lock

_ZONE = ZoneInfo("Asia/Shanghai")
_WINDOWS = ((0, 5), (11, 14), (18, 23))
_PRIMARY_LOCKS = (
    "lock:daily_pipeline",
    "lock:a_stock_daily_pipeline",
    "lock:a_stock_fundamental",
    "lock:a_stock_fundamental_pipeline",
    "lock:daily_digest",
    "lock:indicator_pipeline",
)
_LOG = logging.getLogger(__name__)


def run_once(*, operator: bool = False, resume_amount: str | None = None) -> dict:
    """An explicit operator call bypasses only the hour check, never the safety checks."""
    now = datetime.now(_ZONE)
    if operator is not True and not any(start <= now.hour <= end for start, end in _WINDOWS):
        return {"status": "outside_window"}

    phase = "gate"
    try:
        with redis_lock("ashare_archive", expire_seconds=600) as acquired:
            if not acquired:
                return {"status": "locked"}
            client = get_redis_client()
            if client.exists("ashare_archive:pause"):
                return {"status": "paused"}
            # Dispatch releases daily_pipeline before the indicator worker finishes.
            # Check recent trading-date reservations across weekends and holidays.
            reservations = [
                key
                for lag in range(15)
                for key in indicator_reservation._keys(now.date() - timedelta(days=lag))
            ]
            if client.exists(*_PRIMARY_LOCKS, *reservations):
                return {"status": "primary_busy"}
            if disk_usage("/").free < 14 * 1024**3:
                return {"status": "low_disk"}

            phase = "worker"
            from app.services.ashare_archive import run_next

            if resume_amount is not None:
                if operator is not True:
                    return {"status": "not_eligible"}
                return run_next(resume_amount=resume_amount)
            return run_next()
    except Exception:
        # Avoid APScheduler logging provider URLs, parameters or SQL from the exception.
        _LOG.error("A-share archive %s failed", phase)
        return {"status": "error", "phase": phase}


def register(scheduler) -> None:
    scheduler.add_job(
        run_once,
        trigger=CronTrigger(
            hour=",".join(f"{start}-{end}" for start, end in _WINDOWS),
            minute="3-53/5",
            timezone=_ZONE,
        ),
        id="ashare_archive",
        name="A股历史行情与估值分批补录",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=60,
    )
