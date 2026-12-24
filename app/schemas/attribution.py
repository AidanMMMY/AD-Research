"""Attribution Pydantic schemas."""


from pydantic import BaseModel


class AttributionBreakdown(BaseModel):
    """Attribution breakdown."""

    allocation_effect: float
    gross_timing_effect: float | None = None
    cost_effect: float | None = None
    selection_effect: float
    interaction_effect: float


class AttributionPercentages(BaseModel):
    """Attribution percentages."""

    in_market_pct: float | None = None
    avg_trade_return: float | None = None
    allocation_pct: float | None
    selection_pct: float | None
    interaction_pct: float | None


class TradeStats(BaseModel):
    """Trade statistics."""

    total_trades: int
    winning_trades: int
    losing_trades: int


class AttributionResponse(BaseModel):
    """Attribution analysis response."""

    backtest_id: int
    method: str
    total_return: float
    benchmark_return: float | None
    excess_return: float | None
    attribution: AttributionBreakdown
    summary: AttributionPercentages
    trade_stats: TradeStats
