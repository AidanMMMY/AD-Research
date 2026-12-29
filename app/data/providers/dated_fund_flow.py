"""Trade-date keyed Tushare feeds. No real-time substitutions or fan-out."""

from __future__ import annotations

import math
import re
from datetime import date

from app.data.providers.fund_flow_provider import _RateLimiter
from app.models.fund_flow import DC_BUCKETS

_limiter = _RateLimiter(0.5)
_STOCK = re.compile(r"(?:6\d{5}\.SH|(?:00|30)\d{4}\.SZ|(?:92|8\d|43)\d{4}\.BJ)")
_ETF = re.compile(r"(?:5\d{5}\.SH|1\d{5}\.SZ)")


def _client():
    import tushare as ts

    from app.config import get_settings

    token = get_settings().tushare_token
    return ts.pro_api(token, timeout=15) if token else None


def _number(raw, scale: int = 1) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = float(raw) * scale
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and abs(value) < 1e16 else None


def _pct(raw) -> float | None:
    value = _number(raw)
    return value if value is not None and abs(value) <= 100 else None


def _unique(rows):
    # A duplicate with different values is not a deterministic correction.
    results = {}
    conflicts = set()
    for row in rows:
        key = row["ts_code"]
        if key in results and results[key] != row:
            conflicts.add(key)
        results[key] = row
    return [row for key, row in results.items() if key not in conflicts]


def individual_session(target: date, *, pro=None) -> list[dict]:
    """Tushare doc 349: moneyflow_dc is in 10k CNY, rates already in percent."""
    if pro is None:
        pro = _client()
    if pro is None:
        return []
    _limiter.acquire()
    day = target.strftime("%Y%m%d")
    frame = pro.moneyflow_dc(trade_date=day)
    rows = []
    for item in frame.to_dict("records"):
        code = str(item.get("ts_code"))
        if item.get("trade_date") != day or not _STOCK.fullmatch(code):
            continue
        amount = _number(item.get("net_amount"), 10_000)
        if amount is None:
            continue
        row = {
            "ts_code": code,
            "trade_date": target,
            "source": "tushare_dc",
            "main_net_inflow": amount,
            "main_net_pct": _pct(item.get("net_amount_rate")),
        }
        for field, name in (
            ("elg", "super_large"),
            ("lg", "large"),
            ("md", "medium"),
            ("sm", "small"),
        ):
            row[f"{name}_net"] = _number(item.get(f"buy_{field}_amount"), 10_000)
            row[f"{name}_pct"] = _pct(item.get(f"buy_{field}_amount_rate"))
        rows.append(row)
    return [row for row in _unique(rows) if not all(row[k] == 0 for k in DC_BUCKETS)]


def etf_shares(target: date, *, pro=None) -> list[dict]:
    """Tushare doc 207: fund_share.fd_share in 10k units. ETF only."""
    if pro is None:
        pro = _client()
    if pro is None:
        return []
    _limiter.acquire()
    day = target.strftime("%Y%m%d")
    frame = pro.fund_share(trade_date=day)
    rows = []
    for item in frame.to_dict("records"):
        code = str(item.get("ts_code"))
        if (
            item.get("trade_date") != day
            or not _ETF.fullmatch(code)
            or item.get("fund_type") != "ETF"
            or item.get("market") != code[-2:]
        ):
            continue
        shares = _number(item.get("fd_share"), 10_000)
        if shares is None or shares <= 0:
            continue
        rows.append({"ts_code": code, "trade_date": target, "shares_outstanding": shares})
    return _unique(rows)
