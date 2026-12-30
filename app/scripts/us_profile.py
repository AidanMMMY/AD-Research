"""python -m app.scripts.us_profile AAPL MSFT [--apply]. No writes by default."""

import argparse
import json
import logging
import time
from datetime import UTC, datetime

from sqlalchemy import text

from app.core.cache import cache_delete, cache_invalidate_pattern
from app.core.database import SessionLocal
from app.services.us_profile import ADS, apply_batch, eligible, plan_common, verify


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
            print(json.dumps(plan_common(db, datetime.now(UTC))))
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
    if set(outcomes.values()) & {"updated", "admitted_ads_no_cap"}:
        cache_invalidate_pattern("etf:list:venue2:*")
        for code in outcomes:
            cache_delete(f"etf:detail:venue2:{code}")
        if admit_ads:
            cache_delete("etf:options:v1")
        # Only size-filtered facets can have changed for existing securities.
        cache_invalidate_pattern('etf:*:*"min_fund_size":[0-9]*')
        cache_invalidate_pattern('etf:*:*"max_fund_size":[0-9]*')
    print("Committed", outcomes)
    return outcomes


if __name__ == "__main__":
    main()
