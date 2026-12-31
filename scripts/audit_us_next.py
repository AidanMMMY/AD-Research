"""Prepare an offline watch queue only. Never fetch quotes, admit symbols or write to a DB.

--sql emits one read-only PostgreSQL export. Feed its JSON array to stdin in audit mode.
The caller supplies the latest *closed* US session explicitly. Current inventory only,
not a historical point-in-time reconstruction or proof of outstanding shares.
"""

import argparse
import csv
import hashlib
import io
import json
import re
import sys
from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

APP = Path(__file__).resolve().parents[1] / "app"
# Deliberately narrow review scope. Common Stock in the directory alone
# cannot rule out an unlisted second class. No automatic admission.
SCOPE = frozenset("SBUX CRM ORCL TGT ABBV AXP CAT PFE".split())
QUERY = """WITH sec AS (
 SELECT DISTINCT ON (s.ticker,s.cik) s.ticker, s.cik, s.company_name, s.form_type,
        s.filing_date, s.report_period, s.accession_number, s.primary_document,
        s.extraction_status, s.created_at,
        count(*) OVER (PARTITION BY s.ticker,s.cik,s.filing_date) AS same_day
 FROM sec_filings s
 WHERE s.form_type IN ('10-Q','10-K','10-Q/A','10-K/A','20-F','40-F') AND s.filing_date<=:asof AND s.source='sec_edgar'
 ORDER BY s.ticker,s.cik,s.filing_date DESC,s.accession_number DESC
), issuers AS (
 SELECT sec.*, count(*) OVER (PARTITION BY cik) AS symbol_count FROM sec
)
SELECT e.code,e.name,e.currency,e.exchange,e.market_cap IS NOT NULL AS has_cap,
       e.us_profile IS NOT NULL AS has_profile,b.close,b.trade_date,b.volume,b.is_synthetic,sec.*
FROM etf_info e
LEFT JOIN instrument_daily_bar b ON b.etf_code=e.code AND b.trade_date=:session AND b.is_synthetic IS FALSE
LEFT JOIN issuers sec ON sec.ticker||'.US'=e.code
WHERE e.market='US' AND e.instrument_type='STOCK' AND e.status='active'
ORDER BY e.code,sec.cik"""


def export_sql(asof, session):
    sql = QUERY.replace(":asof", f"DATE '{asof.isoformat()}'").replace(
        ":session", f"DATE '{session.isoformat()}'"
    )
    return (
        "BEGIN READ ONLY;\nSET LOCAL statement_timeout='4s';\n"
        f"SELECT json_agg(r) FROM ({sql}) r;\nROLLBACK;"
    )


def issuer_key(name):
    key = re.sub("[^a-z0-9]", "", (name or "").lower())
    return re.sub(r"(?:incorporated|corporation|company|corp|inc|co)$", "", key)


def directory_rows(directory, snapshot):
    found = {}
    for source, field in (("nasdaqlisted", "Symbol"), ("otherlisted", "ACT Symbol")):
        data = (directory / f"{source}.txt").read_bytes()
        if hashlib.sha256(data).hexdigest() != snapshot["files"][source]:
            raise ValueError("directory_hash_mismatch")
        for row in csv.DictReader(io.StringIO(data.decode("utf-8")), delimiter="|"):
            ticker = row[field]
            if ticker not in SCOPE:
                continue
            code = ticker + ".US"
            if code in found:
                raise ValueError("duplicate_directory_symbol")
            venue, name = snapshot["stocks"][code]
            if source == "nasdaqlisted":
                eligible = (
                    venue == "NASDAQ"
                    and row["Market Category"] == "Q"
                    and row["NextShares"] == row["Financial Status"] == "N"
                )
                suffix = " - Common Stock"
            else:
                eligible = (
                    venue == "NYSE"
                    and row["Exchange"] == "N"
                    and row["NASDAQ Symbol"] == row["CQS Symbol"] == ticker
                )
                suffix = " Common Stock"
            security = row["Security Name"]
            if not (
                eligible
                and row["ETF"] == row["Test Issue"] == "N"
                and security.endswith(suffix)
                and issuer_key(security.removesuffix(suffix)) == issuer_key(name)
            ):
                raise ValueError(f"security_mismatch:{ticker}")
            found[code] = (venue, name, security)
    return found


def audit(directory, rows, asof, session):
    def read(name):
        return json.loads((APP / "services" / f"{name}.json").read_text())

    snapshot = read("venue_snapshot")
    pilot = read("us_profile_candidates")
    checks = read("us_profile_review")
    atlas = read("atlas_us")
    tracking = json.loads((APP / "data/static/sec_tickers.json").read_text())["tickers"]
    if any(snapshot[key] != pilot[key] for key in ("files", "as_of")) or (
        checks["directory"] != snapshot["as_of"]
    ):
        raise ValueError("inconsistent_directory")
    if not (
        0 <= (asof - date.fromisoformat(snapshot["as_of"])).days <= 31
        and date.fromisoformat(atlas["as_of"]) <= asof
        and 0 <= (asof - session).days <= 7
    ):
        raise ValueError("stale_or_future_inputs")
    listings = directory_rows(directory, snapshot)
    known = set(pilot["instruments"]) | set(checks["candidates"])
    population = Counter(r["code"] for r in rows)
    unique = [
        Counter(item["cik"] for item in source.values()) for source in (tracking, atlas["items"])
    ]
    db_ciks = Counter(r["cik"] for r in rows if r["cik"])
    pending, holds = {}, {}
    by_code = {r["code"]: r for r in rows}
    for symbol in sorted(SCOPE):
        code = symbol + ".US"
        row = by_code.get(code)
        if code in known:
            holds[code] = "prior_review"
            continue
        if not row or population[code] != 1 or code not in listings:
            holds[code] = "missing_or_ambiguous"
            continue
        venue, name, security = listings[code]
        if row["has_cap"] is not False or row["has_profile"] is not False:
            holds[code] = "profile_exists"
            continue
        cik = row["cik"]
        track, entry = tracking.get(symbol, {}), atlas["items"].get(code, {})
        if not (
            row["ticker"] == symbol
            and row["symbol_count"] == 1
            and re.fullmatch(r"\d{10}", cik or "")
            and cik == track.get("cik") == entry.get("cik")
            and all(count[cik] == 1 for count in [*unique, db_ciks])
            and row["name"] == entry.get("name") == name
            and issuer_key(name) == issuer_key(track.get("name")) == issuer_key(row["company_name"])
        ):
            holds[code] = "issuer_unconfirmed"
            continue
        if not (
            row["currency"] == "USD"
            and row["is_synthetic"] is False
            and row["trade_date"] == session.isoformat()
            and (row["volume"] or 0) > 0
            and (price := Decimal(str(row["close"] or 0))).is_finite()
            and price > 0
        ):
            holds[code] = "session_not_verified"
            continue
        accession, document = row["accession_number"], row["primary_document"]
        catalogued = datetime.fromisoformat(row["created_at"]) if row["created_at"] else None
        if not (
            row["form_type"] in ("10-K", "10-Q")
            and row["same_day"] == 1
            and catalogued
            and catalogued.tzinfo
            and catalogued.astimezone(ZoneInfo("America/New_York")).date() <= asof
            and row["report_period"]
            and row["filing_date"]
            and date.fromisoformat(row["report_period"]) <= date.fromisoformat(row["filing_date"])
            and 0 <= (asof - date.fromisoformat(row["filing_date"])).days <= 120
            and re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession or "")
            and document == symbol.lower() + "-" + row["report_period"].replace("-", "") + ".htm"
        ):
            holds[code] = "filing_unconfirmed"
            continue
        pending[code] = {
            "venue": venue,
            "inventory_venue_mismatch": row["exchange"] != venue,
            "security": security,
            "cik": cik,
            "form": row["form_type"],
            "period": row["report_period"],
            "filed": row["filing_date"],
            "catalogued": row["created_at"],
            "extraction_status": row["extraction_status"],
            "volume": row["volume"],
            "subcent_close": price % Decimal("0.01") != 0,
            "close_usd": str(price),
            "accession": accession,
            "document_target": (
                f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
                f"{accession.replace('-', '')}/{document}"
            ),
        }
    return {
        "active_symbols": len(population),
        "directory_date": snapshot["as_of"],
        "as_of": asof.isoformat(),
        "session": session.isoformat(),
        "pending_cover_and_quote_checks": pending,
        "holds": holds,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sql", action="store_true")
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--asof", type=date.fromisoformat, required=True)
    parser.add_argument("--session", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    if args.sql:
        print(export_sql(args.asof, args.session))
    elif args.directory:
        result = audit(args.directory, json.load(sys.stdin), args.asof, args.session)
        print(json.dumps(result, indent=2))
    else:
        parser.error("use --directory or --sql")
