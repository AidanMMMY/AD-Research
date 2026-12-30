"""Global market indices orchestrator (Phase 5d + 6a).

Pulls daily closes for the major international indices, FX, US
interest rates, and commodities from three sources and upserts them
into the same ``macro_indicator`` table that FRED and akshare already
use:

  * ``yfinance``        — Hang Seng, Nikkei, DAX, FTSE, CAC, ASX,
                          KOSPI, TWSE, NIFTY 50, SENSEX  (Phase 5d)
                        — USD/CNY, USD/EUR, DXY, USD/JPY  (Phase 6a)
                        — ^TNX (10Y), ^TYX (30Y)          (Phase 6a)
                        — CL=F (WTI), BZ=F (Brent)        (Phase 6a)
  * ``akshare``         — 上证综指 (sh000001), 深证成指 (sz399001),
                          沪深300 (sh000300)

Region tagging:
  * Stock indices + DXY / USDJPY / Brent / WTI are tagged
    ``region='global'`` (cross-border).
  * USD/CNY, USD/EUR, 10Y, 30Y are tagged ``region='us'`` to match
    the FRED ``us_*`` series already in the table — this is what
    lets ``MacroDataService.latest_snapshot`` pick the newer source
    on the (code, region) tie-break.

Source tag distinguishes them downstream: ``source='yfinance'`` and
``source='akshare'`` respectively.

Designed to be invoked from:
  - APScheduler daily at 16:00 Asia/Shanghai (after Asia close)
  - Admin manual refresh API
  - One-shot CLI / test fixtures

The orchestrator is defensive: a single ticker failure (network
blip, rate limit, schema change) is logged and skipped — the batch
never crashes the scheduler.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from app.core.database import SessionLocal
from app.core.etl_log_helper import record_etl
from app.services.macro_service import MacroDataService

logger = logging.getLogger(__name__)


# Static registry of A-share indices we pull from akshare.  Each
# entry maps the akshare symbol → the internal macro_indicator code
# used across the platform.
A_SHARE_INDEX_REGISTRY: list[dict[str, str]] = [
    {"symbol": "sh000001", "code": "global_shcomp",  "name_zh": "上证综指"},
    {"symbol": "sz399001", "code": "global_szse",    "name_zh": "深证成指"},
    {"symbol": "sh000300", "code": "global_csi300",  "name_zh": "沪深300"},
]


def fetch_a_share_indices(lookback_days: int = 30) -> list[dict]:
    """Fetch A-share index daily bars from akshare.

    Returns observations shaped as
    ``{code, period, value, name_zh, unit}`` (one row per index-day).
    Per-symbol failures are logged and skipped.
    """
    from app.data.providers.akshare_provider import AkshareProvider

    provider = AkshareProvider()
    out: list[dict] = []
    for entry in A_SHARE_INDEX_REGISTRY:
        try:
            rows = provider.fetch_a_share_index_daily(
                symbol=entry["symbol"],
                code=entry["code"],
                name_zh=entry["name_zh"],
                lookback_days=lookback_days,
            )
            out.extend(rows)
        except Exception as exc:  # noqa: BLE001 - defensive
            logger.warning(
                "[global_indices] akshare fetch failed for %s: %s",
                entry["symbol"], exc,
            )
    return out


def fetch_a_share_ohlcv(lookback_days: int = 40) -> list[dict]:
    """Fetch A-share index daily OHLCV bars from akshare（详情页 K 线）.

    Returns bar dicts shaped as ``{code, trade_date, open, high, low,
    close, volume, source="akshare"}`` — one row per index-day, ready
    for ``GlobalIndexBarService.upsert_bars``.  Per-symbol failures are
    logged and skipped; the batch never raises.

    ``lookback_days=None`` pulls full history (backfill script); the
    daily refresh uses the default 40-day window.
    """
    from app.data.providers.akshare_provider import AkshareProvider

    provider = AkshareProvider()
    out: list[dict] = []
    for entry in A_SHARE_INDEX_REGISTRY:
        try:
            rows = provider.fetch_a_share_index_daily_ohlcv(
                symbol=entry["symbol"],
                code=entry["code"],
                lookback_days=lookback_days,
            )
            out.extend(rows)
        except Exception as exc:  # noqa: BLE001 - defensive
            logger.warning(
                "[global_indices] akshare OHLCV fetch failed for %s: %s",
                entry["symbol"], exc,
            )
    return out


def fetch_international_indices() -> list[dict]:
    """Fetch international indices via yfinance.

    Returns observations shaped as
    ``{code, period, value, prev_close, name_zh, name_en, unit}``.
    Per-ticker failures are logged and skipped inside
    ``fetch_all_global_indices``.
    """
    from app.data.providers.yfinance_indices_provider import fetch_all_global_indices

    try:
        return fetch_all_global_indices()
    except Exception as exc:  # noqa: BLE001 - last-resort guard
        logger.exception("[global_indices] yfinance batch crashed: %s", exc)
        return []


def fetch_macro_fx_rates_commodities() -> dict[str, list[dict]]:
    """Fetch FX / rates / commodities via yfinance (Phase 6a).

    Returns ``{region: [observations]}`` so each region can be
    upserted separately — the FX / rates codes that share a ``us_*``
    FRED row need ``region='us'`` so the snapshot can pick the newer
    source on the (code, region) tie-break.

    Per-ticker failures are logged inside ``fetch_yfinance_macro_latest``
    and skipped; an exception that escapes the inner fetcher is
    caught here as a last-resort guard so the batch never crashes.
    """
    from app.data.providers.yfinance_indices_provider import (
        fetch_yfinance_macro_latest,
    )

    try:
        return fetch_yfinance_macro_latest()
    except Exception as exc:  # noqa: BLE001 - last-resort guard
        logger.exception("[global_indices] yfinance macro batch crashed: %s", exc)
        return {}


def fetch_all_global_indices() -> list[dict]:
    """Combined orchestrator: A-share (akshare) + international (yfinance).

    Returned observations are tagged with ``code`` only — the caller
    is responsible for setting ``region`` and ``source`` on upsert
    (the orchestrator does not mutate the dict shape so the same
    rows can be reused by both the realtime endpoint and the
    persistent upsert path).

    Phase 6a note: this call site is used by the realtime endpoint
    (``/api/v1/macro/indices/global``) which already supports
    per-region lookups.  It intentionally does NOT include the
    FX / rates / commodities batch — those go through
    ``fetch_macro_fx_rates_commodities`` and are persisted by
    ``run_global_indices_refresh`` with their per-row ``region``
    intact so they share the (code, region) key with the FRED rows.
    """
    a_share = fetch_a_share_indices()
    international = fetch_international_indices()
    logger.info(
        "[global_indices] a_share=%d international=%d total=%d",
        len(a_share), len(international), len(a_share) + len(international),
    )
    return a_share + international


# ---------------------------------------------------------------------------
# Write path — used by the scheduler and the admin manual-refresh endpoint.
# ---------------------------------------------------------------------------


def _cn_input_coverage(started, cards, bars, counts):
    """Measure the two normalized inputs, never infer freshness from upsert totals."""
    import math
    from datetime import date
    from zoneinfo import ZoneInfo

    from app.core.calendar import CalendarCoverageError, last_n_trading_days
    from app.services.backtest_market import completed_through

    local = started.astimezone(ZoneInfo("Asia/Shanghai"))
    through = completed_through("cn_a", local.date(), started)
    try:
        sessions = last_n_trading_days(1, through)
    except CalendarCoverageError:
        sessions = []
    if not sessions:
        return {"reason": "calendar_unavailable"}

    expected = sessions[0]
    check = {"expected": expected.isoformat()}
    for key, rows, stamp, field in (
        ("akshare", cards, "period", "value"),
        ("akshare_ohlcv", bars, "trade_date", "close"),
    ):
        days = {item["code"]: set() for item in A_SHARE_INDEX_REGISTRY}
        for row in rows:
            code = row.get("code")
            if code not in days:
                continue
            try:
                day = date.fromisoformat(str(row.get(stamp)))
                price = float(row.get(field))
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(price) and price > 0:
                days[code].add(day)
        missing = sorted(code for code, values in days.items() if expected not in values)
        check[key] = {
            "latest": {
                code: max(values).isoformat() if values else None for code, values in days.items()
            },
            "missing": missing,
            "write_count_matches": counts.get(key, {}).get("written") == len(rows),
        }
        if missing or not check[key]["write_count_matches"]:
            check["reason"] = "cn_index_coverage_incomplete"
    return check


@record_etl("global_indices_daily", source="yfinance+akshare")
def run_global_indices_refresh() -> dict[str, Any]:
    """Fetch + upsert global indices into ``macro_indicator``.

    Returns a summary dict with per-source counts so the scheduler log
    / manual-refresh endpoint can report what happened:

      * ``fetched`` — total observations returned by providers
      * ``written`` — total rows upserted into the table
      * ``per_source`` — {source: {"fetched", "written"}}
      * ``failed``   — list of codes that failed (best-effort)
      * ``started_at`` / ``finished_at`` — UTC timestamps

    Never raises — failures inside any single provider are logged and
    skipped so the scheduler keeps running.
    """
    started = datetime.now(UTC)
    a_share = fetch_a_share_indices()
    international = fetch_international_indices()
    macro_by_region = fetch_macro_fx_rates_commodities()

    db = SessionLocal()
    try:
        service = MacroDataService(db)
        per_source: dict[str, dict[str, Any]] = {}
        failed: list[str] = []

        # ── akshare / A-share ──
        if a_share:
            try:
                written_cn = service.upsert_observations(
                    region="global",
                    source="akshare",
                    observations=a_share,
                )
                per_source["akshare"] = {
                    "fetched": len(a_share),
                    "written": written_cn,
                }
            except Exception as exc:  # noqa: BLE001 - defensive
                logger.exception(
                    "[global_indices] akshare upsert failed: %s", exc,
                )
                failed.extend({obs["code"] for obs in a_share})
                per_source["akshare"] = {"fetched": len(a_share), "written": 0}
        else:
            per_source["akshare"] = {"fetched": 0, "written": 0}

        # ── yfinance / international stock indices ──
        if international:
            try:
                written_yf = service.upsert_observations(
                    region="global",
                    source="yfinance",
                    observations=international,
                )
                per_source["yfinance"] = {
                    "fetched": len(international),
                    "written": written_yf,
                }
            except Exception as exc:  # noqa: BLE001 - defensive
                logger.exception(
                    "[global_indices] yfinance upsert failed: %s", exc,
                )
                failed.extend({obs["code"] for obs in international})
                per_source["yfinance"] = {
                    "fetched": len(international),
                    "written": 0,
                }
        else:
            per_source["yfinance"] = {"fetched": 0, "written": 0}

        # ── yfinance / macro FX + rates + commodities (Phase 6a) ──
        # Upsert per-region so yfinance rows share the (code, region) key
        # with the FRED rows for the same code.  ``latest_snapshot`` can
        # then pick the newer source on the (code, region) tie-break.
        for region, obs in macro_by_region.items():
            key = f"yfinance_macro_{region}"
            if not obs:
                per_source[key] = {"fetched": 0, "written": 0}
                continue
            try:
                written = service.upsert_observations(
                    region=region,
                    source="yfinance",
                    observations=obs,
                )
                per_source[key] = {
                    "fetched": len(obs),
                    "written": written,
                }
            except Exception as exc:  # noqa: BLE001 - defensive
                logger.exception(
                    "[global_indices] %s upsert failed: %s", key, exc,
                )
                failed.extend({o["code"] for o in obs})
                per_source[key] = {"fetched": len(obs), "written": 0}

        # ── OHLCV bars（全球速览详情页 K 线）──
        # 独立的旁路写入 global_index_daily_bar，与上面的
        # macro_indicator 三段 upsert 完全隔离：整段 try/except，
        # 任何失败只记日志/摘要，绝不影响主流程返回值结构。
        ak_bars = []
        try:
            from app.data.providers.yfinance_indices_provider import (
                fetch_yfinance_ohlcv_bars,
            )
            from app.services.macro.global_index_bar_service import (
                GlobalIndexBarService,
            )

            bar_service = GlobalIndexBarService(db)

            yf_bars = fetch_yfinance_ohlcv_bars(period="3mo")
            per_source["yfinance_ohlcv"] = {
                "fetched": len(yf_bars),
                "written": bar_service.upsert_bars(yf_bars),
            }

            ak_bars = fetch_a_share_ohlcv(lookback_days=40)
            per_source["akshare_ohlcv"] = {
                "fetched": len(ak_bars),
                "written": bar_service.upsert_bars(ak_bars),
            }
        except Exception as exc:  # noqa: BLE001 - defensive
            logger.exception("[global_indices] OHLCV bars segment failed: %s", exc)
            per_source.setdefault(
                "yfinance_ohlcv", {"fetched": 0, "written": 0}
            )
            per_source.setdefault(
                "akshare_ohlcv", {"fetched": 0, "written": 0}
            )

        finished = datetime.now(UTC)
        macro_fetched = sum(len(v) for v in macro_by_region.values())
        total_fetched = len(a_share) + len(international) + macro_fetched
        total_written = sum(s.get("written", 0) for s in per_source.values())
        coverage = _cn_input_coverage(started, a_share, ak_bars, per_source)
        per_source["akshare"]["cn_input_coverage"] = coverage

        logger.info(
            "[global_indices] refresh done: fetched=%d written=%d failed=%d elapsed=%.1fs",
            total_fetched, total_written, len(failed),
            (finished - started).total_seconds(),
        )

        return {
            "fetched": total_fetched,
            "partial_reason": coverage.get("reason"),
            "written": total_written,
            "per_source": per_source,
            "failed": failed,
            "started_at": started,
            "finished_at": finished,
        }
    except Exception as exc:  # noqa: BLE001 - last-resort guard
        logger.exception("[global_indices] refresh crashed: %s", exc)
        return {
            "fetched": 0,
            "written": 0,
            "per_source": {},
            "failed": ["__job__"],
            "error": str(exc),
            "started_at": started,
            "finished_at": datetime.now(UTC),
        }
    finally:
        db.close()
