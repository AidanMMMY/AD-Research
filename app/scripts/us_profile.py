"""python -m app.scripts.us_profile AAPL MSFT [--apply]. No writes by default."""

import argparse
import json
import logging
import time
from datetime import UTC, date, datetime

from sqlalchemy import text

from app.core.cache import cache_delete, cache_invalidate_pattern
from app.core.database import SessionLocal
from app.services.us_profile import (
    ADS,
    CORE,
    NY,
    apply_batch,
    eligible,
    is_closed,
    plan_common,
    rotating_batch,
    verify,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("symbols", nargs="*")
    parser.add_argument(
        "--plan", action="store_true", help="Local common stock coverage only, no quotes requested"
    )
    parser.add_argument("--apply", action="store_true", help="Commit checked profiles")
    parser.add_argument("--admit-ads", action="store_true", help="Enable ADS for normal ETL")
    args = parser.parse_args()
    if args.plan:
        if args.apply or args.admit_ads or args.symbols:
            parser.error("--plan cannot request or write quotes")
        with SessionLocal() as db:
            if db.get_bind().dialect.name == "postgresql":
                db.execute(text("SET TRANSACTION READ ONLY"))
                db.execute(text("SET LOCAL statement_timeout = '5s'"))
            now = datetime.now(UTC)
            plan = plan_common(db, now)
            plan["rotation_today_ny"] = rotating_batch(plan, now.astimezone(NY).date())
            print(json.dumps(plan))
        return
    codes = [s.upper().removesuffix(".US") + ".US" for s in args.symbols]
    if not codes or len(set(codes)) != len(codes) or len(codes) > (3 if args.admit_ads else 4):
        parser.error("Select up to four distinct stocks or three ADS")
    refresh(codes, admit_ads=args.admit_ads, apply=args.apply)


def refresh(codes: list[str], *, admit_ads=False, apply=False):
    if not 1 <= len(codes) <= (3 if admit_ads else 4) or len(set(codes)) != len(codes):
        raise ValueError("invalid_size")
    for code in codes:
        eligible(code, datetime.now(UTC))
        if (code in ADS) != admit_ads:
            raise ValueError("Use --admit-ads separately for ADS")
    import yfinance as yf

    logging.getLogger("yfinance").disabled = True
    quotes, observations = {}, {}
    for idx, code in enumerate(codes):
        if idx:
            time.sleep(3)
        try:
            q = yf.Ticker(code.removesuffix(".US")).get_info()
        except Exception as exc:
            raise RuntimeError(f"{code} upstream stopped ({type(exc).__name__})") from None
        observations[code] = datetime.now(UTC)
        profile = verify(code, q, observations[code])
        quotes[code] = q
        print(code, profile.model_dump_json(exclude_none=True))
    if not apply:
        print("Preview only. No database connection or writes.")
        return
    with SessionLocal.begin() as db:
        outcomes = apply_batch(
            db, quotes, datetime.now(UTC), admit_ads=admit_ads, observations=observations
        )
    _invalidate(outcomes, admit_ads)
    print("Committed", outcomes)
    return outcomes


def _invalidate(outcomes, admit_ads=False):
    if set(outcomes.values()) & {"updated", "admitted_ads_no_cap", "created", "refreshed"}:
        cache_invalidate_pattern("etf:list:venue2:*")
        for code in outcomes:
            cache_delete(f"etf:detail:venue2:{code}")
        if admit_ads:
            cache_delete("etf:options:v1")
        # Only size-filtered facets can have changed for existing securities.
        cache_invalidate_pattern('etf:*:*"min_fund_size":[0-9]*')
        cache_invalidate_pattern('etf:*:*"max_fund_size":[0-9]*')


def refresh_rotation(codes: list[str], day: date):
    """Scheduled, after-close only. Reject a bad symbol locally; stop on upstream failure."""
    now = datetime.now(NY)
    if day != now.date() or now.hour < 16 or is_closed(day):
        return {"skipped": True, "skip_reason": "outside_session"}
    if not 1 <= len(codes) <= 4 or len(set(codes)) != len(codes):
        raise ValueError("invalid_size")
    for code in codes:
        if code in CORE or eligible(code, now)["kind"] != "COMMON":
            raise ValueError("not_rotation_stock")
    import yfinance as yf

    observations = {}
    outcomes = {}
    for index, code in enumerate(codes):
        if index:
            time.sleep(3)
        try:
            quote = yf.Ticker(code.removesuffix(".US")).get_info()
            if not isinstance(quote, dict) or not quote.get("symbol"):
                raise RuntimeError("empty_response")
        except Exception as exc:
            outcomes[code] = "upstream_stopped:" + type(exc).__name__
            outcomes.update(dict.fromkeys(codes[index + 1 :], "not_attempted"))
            break
        observations[code] = (quote, datetime.now(UTC))
    # No transaction or locks while waiting for quotes. SQL errors still roll back everything.
    if observations:
        with SessionLocal.begin() as db:
            for code, (quote, seen) in observations.items():
                try:
                    with db.begin_nested():
                        result = apply_batch(
                            db,
                            {code: quote},
                            datetime.now(UTC),
                            observations={code: seen},
                            rotation_day=day,
                        )
                except ValueError as exc:
                    reason = str(exc)
                    outcomes[code] = "rejected:" + (
                        reason if reason.isidentifier() else "invalid_data"
                    )
                else:
                    outcomes.update(result)
        _invalidate(outcomes)
    failures = [c for c in codes if outcomes[c] not in {"created", "refreshed", "no_newer_quote"}]
    result = {
        "written": sum(o in {"created", "refreshed"} for o in outcomes.values()),
        "per_source": outcomes,
    }
    if len(failures) == len(codes):
        result["error"] = "no_valid_rotation_quote"
    elif failures:
        result["failed"] = failures
    return result


if __name__ == "__main__":
    main()
