"""Point-in-time US venue evidence. Do not infer venue from a price feed default."""

import json
from pathlib import Path

from sqlalchemy import and_, or_, tuple_

from app.models.etf import ETFInfo

SNAPSHOT = json.loads(Path(__file__).with_name("venue_snapshot.json").read_text())
PILOT = json.loads(Path(__file__).with_name("us_profile_candidates.json").read_text())
STOCKS = dict(SNAPSHOT["stocks"])
if PILOT["files"] == SNAPSHOT["files"] and PILOT["as_of"] == SNAPSHOT["as_of"]:
    for code, entry in PILOT["instruments"].items():
        if entry["kind"] == "ADS":
            STOCKS.setdefault(code, [entry["venue"], entry["name"]])
# Reviewed short names for these exact tickers only. Do not apply prefix matching.
ALIASES = {"AAPL.US": ("Apple",), "JPM.US": ("JPMorgan",)}


def names(code):
    return (STOCKS[code][1], *ALIASES.get(code, ()))



def venue(row):
    if row.market != "US" or row.instrument_type != "STOCK":
        return row.exchange, None
    record = STOCKS.get(row.code)
    if record:
        if row.name not in names(row.code):
            return None, None
        return record[0], SNAPSHOT["as_of"]
    return (None if row.exchange == "NYSE" else row.exchange), None


def venue_filter(value):
    us = and_(ETFInfo.market == "US", ETFInfo.instrument_type == "STOCK")
    matches = [(code, name) for code, (exchange, _) in STOCKS.items() if exchange == value for name in names(code)]
    return or_(
        and_(~us, ETFInfo.exchange == value),
        and_(us, tuple_(ETFInfo.code, ETFInfo.name).in_(matches)),
        and_(us, ETFInfo.code.not_in(list(STOCKS)), ETFInfo.exchange == value, value != "NYSE"),
    )
