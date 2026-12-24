"""Instrument metadata and daily-bar cutoffs shared by research engines."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.models.etf import ETFInfo

_MARKETS = {
    "A股": "cn_a",
    "SH": "cn_a",
    "SZ": "cn_a",
    "BJ": "cn_a",
    "CN_A": "cn_a",
    "US": "us",
    "美股": "us",
    "HK": "hk",
    "港股": "hk",
    "JP": "jp",
    "日股": "jp",
    "CRYPTO": "crypto",
}
_CURRENCIES = {"cn_a": "CNY", "us": "USD", "hk": "HKD", "jp": "JPY", "crypto": "USDT"}
_SESSION_CLOSE = {
    "cn_a": ("Asia/Shanghai", time(15)),
    "us": ("America/New_York", time(16)),
    "hk": ("Asia/Hong_Kong", time(16)),
    "jp": ("Asia/Tokyo", time(15, 30)),
}


def instrument_profile(code: str, info: ETFInfo | None) -> tuple[str, str, str]:
    """Use stored metadata first, with legacy code suffixes as a fallback."""
    kind = (getattr(info, "instrument_type", None) or "STOCK").upper()
    label = (getattr(info, "market", None) or "").upper()
    suffix = code.upper().rsplit(".", 1)[-1]
    if kind == "CRYPTO" or label == "CRYPTO" or code.upper().endswith("USDT"):
        market = "crypto"
    else:
        market = _MARKETS.get(label) or _MARKETS.get(suffix) or ("other" if label else "cn_a")
    currency = getattr(info, "currency", None) or _CURRENCIES.get(market, "unknown")
    return market, kind, currency


def completed_through(market: str, requested: date, now: datetime) -> date:
    """Cap a decision date at the last completed regular session in local time."""
    zone, close = _SESSION_CLOSE.get(market, ("UTC", None))
    local = now.astimezone(ZoneInfo(zone))
    cutoff = local.date()
    if close is None or local.time() < close:
        cutoff -= timedelta(days=1)
    return min(cutoff, requested)
