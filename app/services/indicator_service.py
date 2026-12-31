"""Technical indicator business logic service.

Provides queries for latest, historical, and batch technical indicators.
"""

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.cache import cache_get, cache_set
from app.data.adjustment_quality import check_indicator_history, check_latest_batch, mixed_basis_atr
from app.models.etf import ETFIndicator, ETFInfo
from app.schemas.indicators import IndicatorBatchResponse, IndicatorResponse
from app.services.crypto_evidence import eligible_indicator


class IndicatorService:
    """Service for technical indicator queries."""

    def __init__(self, db: Session):
        self.db = db

    def _latest_rows(self, codes: list[str]) -> list[ETFIndicator]:
        # One descending index probe per requested code. Resolve the actual
        # last date before validation; never substitute an older usable row.
        latest_date = (
            select(ETFIndicator.trade_date)
            .where(ETFIndicator.etf_code == ETFInfo.code)
            .order_by(ETFIndicator.trade_date.desc())
            .limit(1)
            .correlate(ETFInfo)
            .scalar_subquery()
        )
        return (
            self.db.query(ETFIndicator)
            .select_from(ETFInfo)
            .join(
                ETFIndicator,
                (ETFIndicator.etf_code == ETFInfo.code) & (ETFIndicator.trade_date == latest_date),
            )
            .filter(ETFInfo.code.in_(codes), eligible_indicator(latest=True))
            .all()
        )

    def get_latest(self, code: str) -> IndicatorResponse | None:
        """Get the latest technical indicators for an ETF.

        Args:
            code: ETF code.

        Returns:
            IndicatorResponse or None if no data.
        """
        code = self._resolve_a_share_code(code)
        cache_key = f"indicator:v5:latest:{code}"
        cached = cache_get(cache_key)
        if cached is not None:
            return IndicatorResponse(**cached) if cached else None

        indicators = self._latest_rows([code])
        if indicators:
            day = indicators[0].trade_date
            check_indicator_history(self.db, code, day, day)
        response = self._to_response(indicators[0]) if indicators else None
        cache_set(cache_key, response.model_dump() if response else None, ttl=300)
        return response

    def _resolve_a_share_code(self, code: str) -> str:
        """A 股无后缀（510300）→ 补交易所后缀（510300.SH）。

        2026-08-08 功能审计：详情页首次加载时次级请求可能用无后缀 code，
        后端补全后避免 404（详情页随后会用规范 code 重定向）。
        """
        if not code or not code.isdigit():
            return code
        for suffix in (".SH", ".SZ", ".BJ"):
            candidate = code + suffix
            exists = (
                self.db.query(ETFIndicator.etf_code)
                .filter(ETFIndicator.etf_code == candidate)
                .first()
            )
            if exists:
                return candidate
        return code

    def get_history(
        self,
        code: str,
        start: date | None = None,
        end: date | None = None,
        *,
        limit: int | None = None,
    ) -> list[IndicatorResponse]:
        """Get historical technical indicators for an ETF.

        Args:
            code: ETF code.
            start: Start date (inclusive).
            end: End date (inclusive).
            limit: Most recent eligible observations, returned oldest first.

        Returns:
            List of IndicatorResponse.
        """
        code = self._resolve_a_share_code(code)
        cache_key = f"indicator:v5:history:{code}:{start}:{end}:{limit}"
        cached = cache_get(cache_key)
        if cached is not None:
            return [IndicatorResponse(**item) for item in cached]

        query = (
            self.db.query(ETFIndicator)
            .outerjoin(ETFInfo, ETFInfo.code == ETFIndicator.etf_code)
            .filter(ETFIndicator.etf_code == code, eligible_indicator(latest=False))
        )

        if start:
            query = query.filter(ETFIndicator.trade_date >= start)
        if end:
            query = query.filter(ETFIndicator.trade_date <= end)

        if limit is None:
            indicators = query.order_by(ETFIndicator.trade_date.asc()).all()
        else:
            indicators = query.order_by(ETFIndicator.trade_date.desc()).limit(limit).all()
            indicators.reverse()
        if indicators:
            check_indicator_history(
                self.db, code, indicators[0].trade_date, indicators[-1].trade_date
            )
        response = [self._to_response(ind) for ind in indicators]
        cache_set(cache_key, [item.model_dump() for item in response], ttl=300)
        return response

    def get_batch(
        self, codes: list[str], fields: list[str] | None = None
    ) -> IndicatorBatchResponse:
        """Get the latest indicators for a batch of ETF codes.

        Args:
            codes: List of ETF codes.
            fields: Optional list of field names to include. If None,
                all fields are returned.

        Returns:
            IndicatorBatchResponse.
        """
        cache_key = f"indicator:v5:batch:{','.join(sorted(codes))}:{','.join(sorted(fields)) if fields else 'all'}"
        cached = cache_get(cache_key)
        if cached is not None:
            return IndicatorBatchResponse(**cached)

        if not codes:
            return IndicatorBatchResponse(items=[], count=0)

        indicators = self._latest_rows(codes)
        check_latest_batch(self.db, indicators)
        items = [self._to_response(ind) for ind in indicators]

        # If fields filter is specified, trim the response
        if fields:
            extra = ["atr14_note"] if "atr14" in fields else []
            items = [
                IndicatorResponse(
                    **{
                        k: getattr(item, k)
                        for k in fields + ["etf_code", "trade_date"] + extra
                        if hasattr(item, k)
                    }
                )
                for item in items
            ]

        response = IndicatorBatchResponse(items=items, count=len(items))
        cache_set(cache_key, response.model_dump(), ttl=300)
        return response

    @staticmethod
    def _to_response(indicator: ETFIndicator) -> IndicatorResponse:
        """Convert an ETFIndicator ORM object to IndicatorResponse."""
        withheld = mixed_basis_atr(indicator.etf_code, indicator.trade_date)
        return IndicatorResponse(
            etf_code=indicator.etf_code,
            trade_date=indicator.trade_date,
            ma5=float(indicator.ma5) if indicator.ma5 is not None else None,
            ma10=float(indicator.ma10)
            if indicator.ma10 is not None
            else None,
            ma20=float(indicator.ma20)
            if indicator.ma20 is not None
            else None,
            ma60=float(indicator.ma60)
            if indicator.ma60 is not None
            else None,
            rsi14=float(indicator.rsi14)
            if indicator.rsi14 is not None
            else None,
            macd_dif=float(indicator.macd_dif)
            if indicator.macd_dif is not None
            else None,
            macd_dea=float(indicator.macd_dea)
            if indicator.macd_dea is not None
            else None,
            macd_hist=float(indicator.macd_hist)
            if indicator.macd_hist is not None
            else None,
            volatility_20d=float(indicator.volatility_20d)
            if indicator.volatility_20d is not None
            else None,
            volatility_60d=float(indicator.volatility_60d)
            if indicator.volatility_60d is not None
            else None,
            max_drawdown_1y=float(indicator.max_drawdown_1y)
            if indicator.max_drawdown_1y is not None
            else None,
            sharpe_1y=float(indicator.sharpe_1y)
            if indicator.sharpe_1y is not None
            else None,
            return_1w=float(indicator.return_1w)
            if indicator.return_1w is not None
            else None,
            return_1m=float(indicator.return_1m)
            if indicator.return_1m is not None
            else None,
            return_3m=float(indicator.return_3m)
            if indicator.return_3m is not None
            else None,
            return_6m=float(indicator.return_6m)
            if indicator.return_6m is not None
            else None,
            return_1y=float(indicator.return_1y)
            if indicator.return_1y is not None
            else None,
            atr14=float(indicator.atr14)
            if indicator.atr14 is not None and not withheld
            else None,
            atr14_note="旧 ATR 混用了不同复权口径，暂不展示，待按同一口径重算。"
            if withheld
            else None,
            bb_upper=float(indicator.bb_upper)
            if indicator.bb_upper is not None
            else None,
            bb_lower=float(indicator.bb_lower)
            if indicator.bb_lower is not None
            else None,
        )
