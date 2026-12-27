"""Spot pair lifecycle and storage checks shared by the crypto daily pipeline."""

from datetime import date
from math import isfinite

from sqlalchemy import and_

# Binance spot notice 6a6de383727f4659a3050f7982e1620f. The final session
# closed at 03:00 UTC. POL/USDT is a different series, not a ticker alias.
LAST_SPOT_DAY = {"MATIC.US": date(2024, 9, 10)}
MIN_STORED_PRICE = 0.0001
MAX_STORED_PRICE = 99_999_999.9999


def retired(code: str, day: date) -> bool:
    return day > LAST_SPOT_DAY.get(code, date.max)


def valid_stored_bar(bar):
    """SQL predicate shared by indicator production and evidence reads."""
    return and_(
        bar.is_synthetic.is_(False),
        bar.low >= MIN_STORED_PRICE,
        bar.high <= MAX_STORED_PRICE,
        bar.open.between(bar.low, bar.high),
        bar.close.between(bar.low, bar.high),
    )


def bar_issue(row) -> str | None:
    """Reject invalid rows independently, before generic normalization."""
    try:
        prices = [float(row[key]) for key in ("open", "high", "low", "close")]
        volume, amount = float(row["volume"]), float(row["amount"])
    except (ValueError, TypeError, OverflowError, KeyError):
        return "invalid_bar"
    if not all(isfinite(p) and 0 < p <= MAX_STORED_PRICE for p in prices):
        return "invalid_bar"
    if min(prices) < MIN_STORED_PRICE:
        return "precision"
    opening, high, low, closing = prices
    if not low <= opening <= high or not low <= closing <= high:
        return "invalid_bar"
    if not 0 <= volume < 2**63 or not 0 <= amount < 10**14:
        return "invalid_bar"
    return None
