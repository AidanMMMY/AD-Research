"""综合资金信号 Provider (akshare 间接信号汇总)。

聚合 5 类间接资金信号：

* 融资融券 — ``ak.stock_margin_detail_sse`` (SSE 每日融资余额)
* 龙虎榜   — ``ak.stock_lhb_detail_em`` (按日，提取披露净买)
* 股东户数 — ``ak.stock_zh_a_gdhs(symbol='最新')`` (最新一期)
* AH 溢价  — 已禁用 (实时快照无 H 股口径，只会产生占位垃圾行)
* 大宗交易 — ``ak.stock_dzjy_mrtj(start, end)`` (按日)

每个方法都返回 ``list[dict]``，按 (ts_code, trade_date) 一一对应，
方便 Pipeline 合成 ``flow_signal`` 记录。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from math import isfinite
from typing import Any

import pandas as pd

from app.core.calendar import CalendarCoverageError, is_trading_day, previous_trading_day
from app.data.lhb import disclosure_window
from app.data.providers.fund_flow_provider import (
    _code_to_ts_code,
    _coerce_date,
    _coerce_float,
    _RateLimiter,
)

logger = logging.getLogger(__name__)


_API_DELAY = 0.3
_BATCH_DELAY = 1.0


@dataclass
class MarginChangeRow:
    """融资余额日变化 (推算)。"""

    ts_code: str
    trade_date: date
    margin_net_change: float | None  # financing_balance_today - yesterday


@dataclass
class LhbNetRow:
    """龙虎榜披露净买。"""

    ts_code: str
    trade_date: date
    lhb_net_buy: float | None  # 龙虎榜净买额 (akshare 原始字段)


@dataclass
class ShareholderRow:
    """股东户数变化。"""

    ts_code: str
    trade_date: date
    shareholder_count_change: float | None  # 股东户数环比 (户)


@dataclass
class AhPremiumRow:
    """AH 溢价 (H 股价格折算成 A 股口径)。"""

    ts_code: str
    trade_date: date
    ah_premium: float | None


@dataclass
class BlockTradeRow:
    """大宗交易折溢价方向代理。"""

    ts_code: str
    trade_date: date
    block_trade_net: float | None  # signed turnover proxy, not reported net purchases


# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------


class FlowSignalsProvider:
    """akshare 间接资金信号汇总。"""

    name = "akshare"

    def __init__(self, api_delay: float = _API_DELAY) -> None:
        self._limiter = _RateLimiter(api_delay)

    # ---- 融资 ----------------------------------------------------------------

    def fetch_margin_change(
        self, target_date: date | None = None
    ) -> list[dict[str, Any]]:
        """SSE 融资余额日变化 (ak.stock_margin_detail_sse)。

        通过查询 target_date 与 前一交易日 两天的融资余额做差分
        得到 ``margin_net_change``。  SZSE 的 ``ak.stock_margin_underlying_info_szse``
        不返回余额数字，不参与。
        """
        import akshare as ak

        target = target_date or date.today()
        try:
            if not is_trading_day(target):
                return []
            prev = previous_trading_day(target)
        except CalendarCoverageError:
            logger.warning("Skipping margin signal without calendar coverage for %s", target)
            return []
        if prev is None:
            return []

        def _fetch_fin_bal(d: date) -> dict[str, float]:
            """return {ts_code: financing_balance}。"""
            try:
                self._limiter.acquire()
                df = ak.stock_margin_detail_sse(date=d.strftime("%Y%m%d"))
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "[FlowSignalsProvider] margin_detail_sse(%s) failed: %s",
                    d, exc,
                )
                return {}
            if df is None or df.empty:
                return {}
            out: dict[str, float] = {}
            for _, row in df.iterrows():
                if _coerce_date(str(row.get("信用交易日期"))) != d:
                    continue
                ts_code = _code_to_ts_code(row.get("标的证券代码"))
                bal = _coerce_float(row.get("融资余额"))
                if ts_code and bal is not None and isfinite(bal):
                    out[ts_code] = bal
            return out

        today_map = _fetch_fin_bal(target)
        if not today_map:
            return []
        prev_map = _fetch_fin_bal(prev)

        out: list[dict[str, Any]] = []
        for ts_code, cur_bal in today_map.items():
            prev_bal = prev_map.get(ts_code)
            if prev_bal is None:
                continue
            change = cur_bal - prev_bal
            out.append({
                "ts_code": ts_code,
                "trade_date": target,
                "margin_net_change": change,
            })
        return out

    # ---- 龙虎榜 --------------------------------------------------------------

    def fetch_lhb_net(self, target_date: date | None = None) -> list[dict[str, Any]]:
        """按目标交易日提取龙虎榜净买额 (ak.stock_lhb_detail_em)。"""
        import akshare as ak

        target = target_date or date.today()
        day = target.strftime("%Y%m%d")

        try:
            self._limiter.acquire()
            df = ak.stock_lhb_detail_em(start_date=day, end_date=day)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "[FlowSignalsProvider] stock_lhb_detail_em failed: %s", exc
            )
            return []

        if df is None or df.empty:
            return []

        out: list[dict[str, Any]] = []
        for _, row in df.iterrows():
            ts_code = _code_to_ts_code(row.get("代码"))
            trade_date = _coerce_date(row.get("上榜日"))
            net_buy = _coerce_float(row.get("龙虎榜净买额"))
            reason = str(row.get("上榜原因", ""))
            # A multi-session sum is not the amount on the publication date.
            if disclosure_window(reason) != "daily":
                continue
            if not (ts_code and trade_date and net_buy is not None and isfinite(net_buy)):
                continue
            out.append({
                "ts_code": ts_code,
                "trade_date": trade_date,
                "lhb_net_buy": net_buy,
            })
        return out

    # ---- 股东户数 ------------------------------------------------------------

    def fetch_shareholder_count(
        self, target_date: date | None = None
    ) -> list[dict[str, Any]]:
        """最新一期股东户数 (ak.stock_zh_a_gdhs)。

        返回字段 ``shareholder_count_change`` = 股东户数变化 (户)；
        akshare 新旧版列名不同 (英文 ``HOLDER_NUM_CHANGE`` /
        中文 ``股东户数-增减``)，已做兼容。
        """
        import akshare as ak

        try:
            self._limiter.acquire()
            df = ak.stock_zh_a_gdhs(symbol="最新")
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "[FlowSignalsProvider] stock_zh_a_gdhs failed: %s", exc
            )
            return []

        if df is None or df.empty:
            return []

        out: list[dict[str, Any]] = []
        for _, row in df.iterrows():
            # akshare 新版将列名从英文改为中文，做中英列名兼容
            ts_code = _code_to_ts_code(row.get("SECURITY_CODE") or row.get("代码"))
            change = _coerce_float(row.get("HOLDER_NUM_CHANGE"))
            if change is None:
                change = _coerce_float(row.get("股东户数-增减"))
            hold_notice = _coerce_date(row.get("HOLD_NOTICE_DATE")) or _coerce_date(
                row.get("公告日期")
            )
            if not (ts_code and change is not None and isfinite(change) and hold_notice):
                continue
            if pd.isna(hold_notice) or (target_date and hold_notice > target_date):
                continue
            out.append({
                "ts_code": ts_code,
                "trade_date": target_date or hold_notice,
                "notice_date": hold_notice,
                "shareholder_count_change": change,
            })
        return out

    # ---- AH 溢价 -------------------------------------------------------------

    def fetch_ah_premium(
        self, target_date: date | None = None
    ) -> list[dict[str, Any]]:
        """AH 溢价 — 当前禁用，恒返回空列表。

        ``ak.stock_zh_ah_spot`` 是腾讯财经实时快照，只给 A 股现价，没有
        H 股折算口径；历史实现每天写入约 201 行 ``ah_premium=None`` 的
        占位垃圾行（六分量全 NULL、score=0）进入 ``flow_signal`` 并集。
        接入真正的跨市场 AH 溢价源之前直接返回空，不再污染并集。
        """
        return []

    # ---- 大宗交易 ------------------------------------------------------------

    def fetch_block_trade(
        self, target_date: date | None = None
    ) -> list[dict[str, Any]]:
        """大宗交易每日统计 (ak.stock_dzjy_mrtj)。单日单只股票的总额。"""
        import akshare as ak

        target = target_date or date.today()
        day = target.strftime("%Y%m%d")

        try:
            self._limiter.acquire()
            df = ak.stock_dzjy_mrtj(start_date=day, end_date=day)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "[FlowSignalsProvider] stock_dzjy_mrtj failed: %s", exc
            )
            return []

        if df is None or df.empty:
            return []

        out: list[dict[str, Any]] = []
        for _, row in df.iterrows():
            ts_code = _code_to_ts_code(row.get("证券代码"))
            trade_date = _coerce_date(row.get("交易日期"))
            amount = _coerce_float(row.get("成交总额"))
            premium = _coerce_float(row.get("折溢率"))
            if not (ts_code and trade_date and amount is not None and isfinite(amount) and amount > 0):
                continue
            # Neutral or missing premium supplies no directional evidence.
            net = None
            if premium is not None and isfinite(premium) and premium != 0:
                net = -amount if premium < 0 else amount
            out.append({
                "ts_code": ts_code,
                "trade_date": trade_date,
                "block_trade_net": net,
            })
        return out
