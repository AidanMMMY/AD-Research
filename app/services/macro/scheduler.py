"""China macro indicator scheduler wrapper.

Iterates over the ``AkshareProvider`` macro fetchers (GDP / CPI / PPI /
M2 / PMI / SHIBOR / RRR), upserts the resulting observations into the
``macro_indicator`` table, and returns a small status summary so the
scheduler log / manual-refresh endpoint can report what happened.

The function is defensive: any single indicator that fails (upstream
rate limit, network blip, schema change) is logged and skipped. The
job never crashes the APScheduler thread.
"""

from __future__ import annotations

import logging
from typing import Any

from app.core.etl_log_helper import record_etl

logger = logging.getLogger(__name__)


# Keep the old AkShare source intact for historical release dates. Do not
# splice those dates into the new economic-period series, even on a source outage.
def _provider_methods(provider):
    from functools import partial

    from app.data.providers.china_observations import eastmoney, shibor

    return [
        ("gdp", "akshare", provider.fetch_china_macro_gdp),  # single-quarter growth
        ("gdp_ytd", "eastmoney", partial(eastmoney, "GDP")),
        ("cpi", "eastmoney", partial(eastmoney, "CPI")),
        ("ppi", "akshare", provider.fetch_china_macro_ppi),
        ("m2", "eastmoney", partial(eastmoney, "CURRENCY_SUPPLY")),
        ("pmi", "eastmoney", partial(eastmoney, "PMI")),
        ("shibor", "tushare", shibor),
        ("rrr", "akshare", provider.fetch_china_macro_rrr),
    ]


@record_etl("china_macro_daily", source="multi_source")
def run_china_macro_refresh() -> dict[str, Any]:
    """Fetch latest China macro indicators and upsert into macro_indicator.

    Returns a dict with:

    * ``fetched`` — total observations returned by the provider (before
      upsert dedup).
    * ``written`` — total rows upserted.
    * ``per_series`` — per-indicator fetched/written counts.
    * ``failed`` — list of indicator names that failed (best-effort).

    Never raises — failures inside any single indicator are logged and
    skipped so the scheduler keeps running.
    """
    from app.core.database import SessionLocal
    from app.data.providers.akshare_provider import AkshareProvider
    from app.data.providers.china_observations import GDP_VINTAGE, nbs_quarterly_gdp
    from app.models.macro import MacroIndicator
    from app.services.macro_service import MacroDataService

    provider = AkshareProvider()
    methods = _provider_methods(provider)

    db = SessionLocal()
    try:
        service = MacroDataService(db)
        if not db.query(MacroIndicator.id).filter_by(
            region="cn", code="gdp_yoy", source="nbs", period=GDP_VINTAGE
        ).first():
            methods.append(("gdp_nbs", "nbs", nbs_quarterly_gdp))
        per_series: dict[str, dict[str, int]] = {}
        failed: list[str] = []
        empty: list[str] = []
        before = {r["code"]: r["period"] for r in service.latest_snapshot("cn")["items"]}
        total_fetched = 0
        total_written = 0

        for name, source, fn in methods:
            try:
                observations = fn() or []
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning(
                    "[china_macro_refresh] %s fetch raised: %s", name, type(exc).__name__
                )
                failed.append(name)
                continue

            if not observations:
                # Empty result is treated as "no fresh data today" rather
                # than a failure — common for monthly indicators whose
                # period hasn't changed.
                empty.append(name)
                per_series[name] = {"fetched": 0, "written": 0}
                continue

            try:
                written = service.upsert_observations(
                    region="cn",
                    source=source,
                    observations=observations,
                )
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning(
                    "[china_macro_refresh] %s upsert failed: %s", name, exc
                )
                db.rollback()
                failed.append(name)
                per_series[name] = {"fetched": len(observations), "written": 0}
                continue

            total_fetched += len(observations)
            total_written += written
            per_series[name] = {
                "fetched": len(observations),
                "written": written,
            }

        # Observe period movement independently of historical rewrites.
        current = service.latest_snapshot("cn")["items"]
        periods = {r["code"]: r["period"] for r in current}
        advanced = sorted(
            code for code, period in periods.items()
            if period and period > (before.get(code) or "")
        )
        stale = sorted(r["code"] for r in current if r["freshness_hint"])
        per_series["observation_health"] = {
            "series": len(periods), "advanced": len(advanced),
            "stale": len(stale), "empty_feeds": len(empty),
        }
        for code, period in periods.items():
            per_series[f"observed_{code}"] = {
                "yyyymmdd": int(period.replace("-", "")) if period else 0,
                "advanced": int(code in advanced),
                "stale": int(code in stale),
            }
        alerts = []
        if stale:
            alerts.append("stale observations: " + ", ".join(stale))
        if empty:
            alerts.append("empty provider responses: " + ", ".join(empty))
        return {
            "periods": periods,
            "advanced": advanced,
            "stale": stale,
            "empty": empty,
            "partial_reason": " / ".join(alerts) or None,
            "fetched": total_fetched,
            "written": total_written,
            "per_series": per_series,
            "failed": failed,
        }
    except Exception as exc:  # pragma: no cover - last-resort guard
        logger.exception("[china_macro_refresh] job failed: %s", exc)
        return {
            "fetched": 0,
            "written": 0,
            "per_series": {},
            "failed": ["__job__"],
            "error": str(exc),
        }
    finally:
        db.close()
