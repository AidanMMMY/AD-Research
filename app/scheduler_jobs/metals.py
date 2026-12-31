"""One small SHFE supplement after the regular close. No catch-up or model calls."""

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from sqlalchemy import select

from app.config import get_settings
from app.core.database import SessionLocal
from app.core.redis_client import get_redis_client, redis_lock
from app.models.futures import FuturesDailyBar
from app.models.metal import MetalObservation
from app.services.ashare_archive_source import ArchiveSourceError, _post
from app.services.metal_observations import FIELDS, METALS, record

LOG = logging.getLogger(__name__)


def collect(day):
    token = get_settings().tushare_token.strip()
    if not token:
        return {"state": "not_configured"}
    with SessionLocal() as db:
        known = set(
            db.scalars(
                select(FuturesDailyBar.code).where(
                    FuturesDailyBar.trade_date == day, FuturesDailyBar.code.in_(METALS)
                )
            )
        )
        if not known:
            return {"state": "no_close"}
        seen = set(
            db.execute(
                select(MetalObservation.code, MetalObservation.dataset).where(
                    MetalObservation.trade_date == day
                )
            )
        )
    counts = {}
    with requests.Session() as s:
        s.trust_env = False
        for api in FIELDS:
            if all((k, api) in seen for k in METALS):
                continue
            params = {"trade_date": day.strftime("%Y%m%d")}
            if api != "fut_mapping":
                params["exchange"] = "SHFE"
            try:
                rows = _post(
                    s,
                    api,
                    params,
                    token,
                    fields_by_api=FIELDS,
                    cap=1000 if api == "fut_wsr" else 2000,
                )
            except ArchiveSourceError as exc:
                counts[api] = exc.reason
                if exc.reason.startswith(
                    ("permission:", "rate:", "http:", "timeout:", "transport:")
                ):
                    get_redis_client().setex(
                        "shfe_supplement:cooldown", max(3600, exc.cooldown), "1"
                    )
                    break
                continue
            with SessionLocal.begin() as db:
                counts.update(record(db, day, {api: rows}))
    return counts


def run_metal_close():
    with redis_lock("shfe_supplement", expire_seconds=300) as acquired:
        if not acquired or get_redis_client().exists(
            "shfe_supplement:cooldown",
            "shfe_supplement:pause",
            "lock:ashare_archive",
            "lock:futures_daily",
            "lock:a_stock_daily_pipeline",
            "lock:a_stock_fundamental_pipeline",
        ):
            return {"state": "busy"}
        day = datetime.now(ZoneInfo("Asia/Shanghai")).date()
        try:
            result = collect(day)
        except Exception as exc:
            raise RuntimeError("SHFE close " + type(exc).__name__) from None
        LOG.info("SHFE supplement %s %s", day, result)
        return result
