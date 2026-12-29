"""ETF 资金流 Provider (akshare)。

两个核心接口：

* ``ak.fund_etf_spot_em()``         — 全部 ETF 现价 + 最新份额 + 成交额
                                       (差分可推申赎代理变量)
* ``ak.fund_etf_fund_daily_em()``   — 当日所有场内交易基金净值/折溢价

``premium_rate = (price - net_value) / net_value * 100``
``shares_change = shares_outstanding_today - shares_outstanding_yesterday``
``inferred_net_inflow = shares_change × price``
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from datetime import date
from math import isfinite
from typing import Any

from app.data.providers.fund_flow_provider import (
    _coerce_date,
    _coerce_float,
    _RateLimiter,
)


def _snapshot_date(value: Any) -> date | None:
    # Require a complete provider date. pandas.NaT is truthy and cannot be a session.
    raw = str(value).strip().removesuffix(".0").removesuffix(" 00:00:00")
    if not re.fullmatch(r"\d{8}|\d{4}[-/]\d{2}[-/]\d{2}", raw):
        return None
    parsed = _coerce_date(raw)
    return parsed if type(parsed) is date else None


def _positive(value: Any) -> float | None:
    n = _coerce_float(value)
    return n if n is not None and isfinite(n) and n > 0 else None


def _premium(price: float | None, nav: float | None) -> float | None:
    return (price / nav - 1) * 100 if price and nav else None


logger = logging.getLogger(__name__)


_API_DELAY = 0.3
_MAX_RETRIES = 2


@dataclass
class EtfFlowRow:
    """单只 ETF 当日资金流。"""

    ts_code: str
    trade_date: date
    price: float | None = None
    net_value: float | None = None
    premium_rate: float | None = None
    shares_outstanding: float | None = None
    shares_change: float | None = None
    turnover: float | None = None
    inferred_net_inflow: float | None = None


# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------


class EtfFlowProvider:
    """akshare ETF 资金流 Provider。"""

    name = "akshare"

    def __init__(self, api_delay: float = _API_DELAY) -> None:
        self._limiter = _RateLimiter(api_delay)
        self.dated_navs: dict[date, dict[str, float]] = {}

    def fetch_etf_spot(self) -> list[dict[str, Any]]:
        """全部 ETF 实时快照 (ak.fund_etf_spot_em)。

        字段映射: ``代码`` → ``ts_code``，``最新价`` → ``price``，``最新份额``
        → ``shares_outstanding``，``成交额`` → ``turnover``，``IOPV实时估值``
        → ``net_value``，用同一行的市价和估值计算折溢价率。
        """
        import akshare as ak

        for attempt in range(_MAX_RETRIES):
            try:
                self._limiter.acquire()
                df = ak.fund_etf_spot_em()
                break
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "[EtfFlowProvider] fund_etf_spot_em attempt %d failed: %s",
                    attempt + 1, exc,
                )
                if attempt == _MAX_RETRIES - 1:
                    return []
                time.sleep(1.0)
        else:
            return []

        if df is None or df.empty:
            return []

        out: list[dict[str, Any]] = []
        for _, row in df.iterrows():
            raw_code = str(row.get("代码", "")).strip()
            if len(raw_code) != 6 or not raw_code.isdigit():
                continue

            if raw_code.startswith("5"):
                ts_code = f"{raw_code}.SH"
            elif raw_code.startswith("1") or raw_code.startswith(("15", "16", "18")):
                ts_code = f"{raw_code}.SZ"
            else:
                continue

            trade_date = _snapshot_date(row.get("数据日期"))
            if not trade_date:
                continue
            price = _positive(row.get("最新价"))
            net_value = _positive(row.get("IOPV实时估值"))
            premium_rate = _premium(price, net_value)
            out.append({
                "ts_code": ts_code,
                "trade_date": trade_date,
                "price": price,
                "net_value": net_value,
                "premium_rate": premium_rate,
                "shares_outstanding": _positive(row.get("最新份额")),
                "turnover": _coerce_float(row.get("成交额")),
            })
        return out

    def fetch_etf_fund_daily(self) -> list[dict[str, Any]]:
        """当日所有场内交易基金净值/折溢价 (ak.fund_etf_fund_daily_em)。

        返回字段: ``ts_code`` / ``trade_date`` / ``price`` / ``net_value`` /
        ``premium_rate``。
        """
        import akshare as ak

        self.dated_navs.clear()
        for attempt in range(_MAX_RETRIES):
            try:
                self._limiter.acquire()
                df = ak.fund_etf_fund_daily_em()
                break
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "[EtfFlowProvider] fund_etf_fund_daily_em attempt %d failed: %s",
                    attempt + 1, exc,
                )
                if attempt == _MAX_RETRIES - 1:
                    return []
                time.sleep(1.0)
        else:
            return []

        if df is None or df.empty:
            return []

        # Headers can be newest-first. Never substitute a previous NAV for a blank cell.
        dated = [
            (day, col) for col in df.columns
            if isinstance(col, str) and col.endswith("-单位净值")
            and (day := _snapshot_date(col.removesuffix("-单位净值"))) is not None
        ]
        if not dated:
            logger.warning("ETF daily data has no dated NAV columns")
            return []
        trade_date, nav_column = max(dated)
        out: list[dict[str, Any]] = []
        for _, row in df.iterrows():
            raw_code = str(row.get("基金代码", "")).strip()
            if len(raw_code) != 6 or not raw_code.isdigit():
                continue
            if raw_code.startswith("5"):
                ts_code = f"{raw_code}.SH"
            elif raw_code.startswith("1"):
                ts_code = f"{raw_code}.SZ"
            else:
                continue

            # Retain dated NAVs separately. Never attach an older NAV to today's quote.
            for day, column in dated:
                if (value := _positive(row.get(column))) is not None:
                    self.dated_navs.setdefault(day, {})[ts_code] = value
            price = _positive(row.get("市价"))
            net_value = _positive(row.get(nav_column))
            if price is None and net_value is None:
                continue
            premium_rate = _premium(price, net_value)
            out.append({
                "ts_code": ts_code,
                "trade_date": trade_date,
                "price": price,
                "net_value": net_value,
                "premium_rate": premium_rate,
            })
        return out

    # ---- 计算 shares_change + inferred_net_inflow -----------------------------

    @staticmethod
    def compute_shares_change_and_inflow(
        today: list[dict[str, Any]],
        yesterday: list[dict[str, Any]] | None,
    ) -> list[dict[str, Any]]:
        """差分昨日份额 → ``shares_change``，再乘以 price 推算 ``inferred_net_inflow``。

        ``yesterday`` 可为 None；为 None 时 shares_change / inferred_net_inflow 都填 None。
        """
        if not yesterday:
            for row in today:
                row["shares_change"] = None
                row["inferred_net_inflow"] = None
            return today

        prev_map: dict[str, float] = {
            str(r.get("ts_code")): r.get("shares_outstanding")  # type: ignore[arg-type]
            for r in yesterday
            if r.get("ts_code") and r.get("shares_outstanding") is not None
        }

        for row in today:
            ts_code = row.get("ts_code")
            cur_shares = _positive(row.get("shares_outstanding"))
            prev_shares = _positive(prev_map.get(ts_code))
            price = _positive(row.get("price"))
            if prev_shares is not None and cur_shares is not None:
                delta = cur_shares - prev_shares
                row["shares_change"] = delta
                if price is not None:
                    row["inferred_net_inflow"] = delta * float(price)
                else:
                    row["inferred_net_inflow"] = None
            else:
                row["shares_change"] = None
                row["inferred_net_inflow"] = None
        return today
