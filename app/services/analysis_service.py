"""Analysis tools business logic service.

Provides correlation analysis, ranking, and screening capabilities.
"""

import hashlib
import json
from typing import Literal

import numpy as np
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.cache import try_cache_get, try_cache_set
from app.models.etf import ETFIndicator, ETFInfo

# /analysis/ranking 与 /analysis/screen 的 "每标的最新指标" 子查询要对
# etf_indicator（~16M 行）做全表 GROUP BY。指标一天一算（日终批），
# 结果缓存 30 分钟即可；key 带全部查询参数哈希，避免不同筛选串味。
_ANALYSIS_CACHE_TTL = 1800  # 30 分钟


def _params_hash(params: dict) -> str:
    """对查询参数做稳定哈希，用于缓存 key（避免 key 过长/特殊字符）。"""
    blob = json.dumps(params, sort_keys=True, default=str)
    return hashlib.md5(blob.encode()).hexdigest()[:16]


class AnalysisService:
    """Service for ETF analysis tools."""

    def __init__(self, db: Session):
        self.db = db

    def correlation_matrix(
        self,
        codes: list[str],
        window: int = 60,
        method: Literal["pearson", "spearman"] = "pearson",
    ) -> dict:
        """Compute the return correlation matrix for a list of ETFs.

        Uses close prices from InstrumentDailyBar to compute daily
        returns, then calculates the correlation over the last `window`
        days.

        Args:
            codes: List of ETF codes.
            window: Number of recent trading days to use.
            method: Correlation method, "pearson" or "spearman".

        Returns:
            Dict with keys: codes, matrix, method.
        """
        from app.data.repositories.price_repository import recent_closes_by_code

        symbols = list(dict.fromkeys(codes))
        prices = recent_closes_by_code(self.db, symbols, window + 1)
        return matched_correlations(symbols, prices, method)

    def ranking(
        self,
        sort_by: str = "sharpe_1y",
        order: Literal["asc", "desc"] = "desc",
        limit: int = 20,
        market: str | None = None,
    ) -> list[dict]:
        """Rank ETFs by a specific indicator field.

        Takes the latest indicator for each ETF and sorts by the
        specified field.

        Args:
            sort_by: Field name to sort by.
            order: "asc" or "desc".
            limit: Maximum number of results.
            market: Optional market filter.

        Returns:
            List of dicts with ETF code, name, and indicator values.
        """
        cache_key = "analysis:ranking:" + _params_hash({
            "sort_by": sort_by, "order": order, "limit": limit, "market": market,
        })
        cached = try_cache_get(cache_key)
        if cached is not None:
            return cached

        # Subquery: latest trade_date per ETF
        latest_dates = (
            self.db.query(
                ETFIndicator.etf_code,
                func.max(ETFIndicator.trade_date).label("latest_date"),
            )
            .group_by(ETFIndicator.etf_code)
            .subquery()
        )

        query = self.db.query(
            ETFIndicator,
            ETFInfo.name.label("etf_name"),
        ).join(
            latest_dates,
            (ETFIndicator.etf_code == latest_dates.c.etf_code)
            & (ETFIndicator.trade_date == latest_dates.c.latest_date),
        ).outerjoin(
            ETFInfo, ETFIndicator.etf_code == ETFInfo.code
        )

        if market:
            query = query.filter(ETFInfo.market == market)

        # Dynamic sort
        sort_column = getattr(ETFIndicator, sort_by, None)
        if sort_column is not None:
            if order == "desc":
                query = query.order_by(sort_column.desc().nullslast())
            else:
                query = query.order_by(sort_column.asc().nullsfirst())

        results = query.limit(limit).all()

        items = [
            {
                "etf_code": r.ETFIndicator.etf_code,
                "etf_name": r.etf_name,
                "trade_date": r.ETFIndicator.trade_date.isoformat(),
                "ma5": float(r.ETFIndicator.ma5)
                if r.ETFIndicator.ma5 is not None
                else None,
                "rsi14": float(r.ETFIndicator.rsi14)
                if r.ETFIndicator.rsi14 is not None
                else None,
                "sharpe_1y": float(r.ETFIndicator.sharpe_1y)
                if r.ETFIndicator.sharpe_1y is not None
                else None,
                "volatility_20d": float(r.ETFIndicator.volatility_20d)
                if r.ETFIndicator.volatility_20d is not None
                else None,
                "return_1y": float(r.ETFIndicator.return_1y)
                if r.ETFIndicator.return_1y is not None
                else None,
                "max_drawdown_1y": float(r.ETFIndicator.max_drawdown_1y)
                if r.ETFIndicator.max_drawdown_1y is not None
                else None,
            }
            for r in results
        ]
        try_cache_set(cache_key, items, ttl=_ANALYSIS_CACHE_TTL)
        return items

    def screen(
        self,
        market: str | None = None,
        category: str | None = None,
        rsi_min: float | None = None,
        rsi_max: float | None = None,
        sharpe_min: float | None = None,
        volatility_max: float | None = None,
    ) -> list[dict]:
        """Screen ETFs based on indicator criteria.

        Takes the latest indicator for each ETF and filters by the
        specified conditions.

        Args:
            market: Optional market filter.
            category: Optional category filter.
            rsi_min: Minimum RSI14 value.
            rsi_max: Maximum RSI14 value.
            sharpe_min: Minimum Sharpe ratio.
            volatility_max: Maximum 20-day volatility.

        Returns:
            List of dicts with ETF code, name, and indicator values.
        """
        cache_key = "analysis:screen:" + _params_hash({
            "market": market, "category": category,
            "rsi_min": rsi_min, "rsi_max": rsi_max,
            "sharpe_min": sharpe_min, "volatility_max": volatility_max,
        })
        cached = try_cache_get(cache_key)
        if cached is not None:
            return cached

        # Subquery: latest trade_date per ETF
        latest_dates = (
            self.db.query(
                ETFIndicator.etf_code,
                func.max(ETFIndicator.trade_date).label("latest_date"),
            )
            .group_by(ETFIndicator.etf_code)
            .subquery()
        )

        query = self.db.query(
            ETFIndicator,
            ETFInfo.name.label("etf_name"),
            ETFInfo.market,
            ETFInfo.category,
        ).join(
            latest_dates,
            (ETFIndicator.etf_code == latest_dates.c.etf_code)
            & (ETFIndicator.trade_date == latest_dates.c.latest_date),
        ).outerjoin(
            ETFInfo, ETFIndicator.etf_code == ETFInfo.code
        )

        if market:
            query = query.filter(ETFInfo.market == market)
        if category:
            query = query.filter(ETFInfo.category == category)
        if rsi_min is not None:
            query = query.filter(ETFIndicator.rsi14 >= rsi_min)
        if rsi_max is not None:
            query = query.filter(ETFIndicator.rsi14 <= rsi_max)
        if sharpe_min is not None:
            query = query.filter(ETFIndicator.sharpe_1y >= sharpe_min)
        if volatility_max is not None:
            # volatility_20d is stored as decimal; API passes % threshold.
            query = query.filter(
                ETFIndicator.volatility_20d <= volatility_max / 100.0
            )

        results = query.all()

        items = [
            {
                "etf_code": r.ETFIndicator.etf_code,
                "etf_name": r.etf_name,
                "market": r.market,
                "category": r.category,
                "trade_date": r.ETFIndicator.trade_date.isoformat(),
                "rsi14": float(r.ETFIndicator.rsi14)
                if r.ETFIndicator.rsi14 is not None
                else None,
                "sharpe_1y": float(r.ETFIndicator.sharpe_1y)
                if r.ETFIndicator.sharpe_1y is not None
                else None,
                "volatility_20d": float(r.ETFIndicator.volatility_20d)
                if r.ETFIndicator.volatility_20d is not None
                else None,
                "return_1y": float(r.ETFIndicator.return_1y)
                if r.ETFIndicator.return_1y is not None
                else None,
                "max_drawdown_1y": float(r.ETFIndicator.max_drawdown_1y)
                if r.ETFIndicator.max_drawdown_1y is not None
                else None,
            }
            for r in results
        ]
        try_cache_set(cache_key, items, ttl=_ANALYSIS_CACHE_TTL)
        return items

def matched_correlations(codes, prices, method):
    """Only compare returns spanning exactly the same two close dates."""
    from math import isfinite

    returns = []
    for code in codes:
        points = sorted(prices.get(code, {}).items())
        series = {}
        for (start, base), (end, close) in zip(points, points[1:], strict=False):
            if base and close and base > 0 and close > 0 and isfinite(base) and isfinite(close):
                value = close / base - 1
                if isfinite(value):
                    series[(start, end)] = value
        returns.append(series)
    n = len(codes)
    matrix = [[None] * n for _ in codes]
    counts = [[0] * n for _ in codes]
    bounds = [[None] * n for _ in codes]
    for i, left in enumerate(returns):
        for j in range(i, n):
            right = returns[j]
            keys = sorted(left.keys() & right.keys())
            counts[i][j] = counts[j][i] = len(keys)
            # These are endpoints of matched returns, not an uninterrupted calendar.
            if keys:
                bounds[i][j] = bounds[j][i] = [str(keys[0][0]), str(keys[-1][1])]
            # Two observations always give an extreme coefficient.
            if len(keys) < 3:
                continue
            x = np.array([left[k] for k in keys])
            y = np.array([right[k] for k in keys])
            if np.ptp(x) < 1e-14 or np.ptp(y) < 1e-14:
                continue
            if method == "spearman":
                from scipy.stats import rankdata

                x, y = rankdata(x), rankdata(y)
            value = float(np.corrcoef(x, y)[0, 1])
            if isfinite(value):
                matrix[i][j] = matrix[j][i] = 1.0 if i == j else value
    return {
        "codes": codes,
        "matrix": matrix,
        "observations": counts,
        "interval_bounds": bounds,
        "method": method,
    }
