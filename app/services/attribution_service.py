"""Performance attribution service.

Single-instrument timing versus a passive buy-and-hold benchmark.
"""

import logging
from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from app.data.repositories import price_repository
from app.models.etl import BacktestResult

logger = logging.getLogger(__name__)

# Threshold below which ``total_return`` is treated as effectively zero
# for the purposes of computing percentage-of-return attribution.  Chosen
# to be well below the precision of a meaningful backtest outcome while
# large enough to absorb floating-point noise.
ZERO_RETURN_EPSILON = 1e-6


class AttributionService:
    """Service for performance attribution analysis."""

    def __init__(self, db: Session):
        self.db = db

    def _parse_date(self, value: Any) -> date | None:
        """Parse a date value from string or date object."""
        if value is None:
            return None
        if isinstance(value, date):
            return value
        if isinstance(value, str):
            return date.fromisoformat(value)
        return None

    def analyze_backtest(self, backtest_id: int, user_id: int | None = None) -> dict[str, Any]:
        """Compare an unlevered single-symbol run with holding that same symbol.

        The benchmark holds from the first close through the last close, with
        no fees. Cash earns zero. Net timing includes costs. Security selection
        and interaction are structurally zero for a single instrument.
        """
        query = self.db.query(BacktestResult).filter(BacktestResult.id == backtest_id)
        if user_id is not None:
            query = query.filter(BacktestResult.user_id == user_id)
        backtest = query.first()
        if not backtest:
            return {"error": "Backtest not found"}

        metrics = backtest.metrics or {}
        trades = backtest.trades or []
        config = backtest.config_snapshot or {}

        total_return = metrics.get("total_return", 0)
        etf_code = config.get("etf_code") or ""
        start_date = self._parse_date(backtest.start_date)
        end_date = self._parse_date(backtest.end_date)

        if metrics.get("error"):
            return {"error": "No valid backtest returns for attribution"}

        # New runs store the benchmark and trading-session counts at execution
        # time. Older runs can only reconstruct them from available daily bars.
        benchmark_return = metrics.get("benchmark_return")
        sessions = metrics.get("trading_days", 0)
        held = metrics.get("days_in_market")
        method = "single_instrument_timing"
        if benchmark_return is None or held is None:
            method = "reconstructed_timing"
            dates: set[date] = set()
            if etf_code and start_date and end_date:
                frame = price_repository.get_bars(
                    self.db, etf_code, start_date, end_date, adjusted=True
                )
                if not frame.empty:
                    dates = set(frame["trade_date"])
                    first = float(frame["adj_close"].iloc[0])
                    if first > 0:
                        benchmark_return = (float(frame["adj_close"].iloc[-1]) / first - 1) * 100
            sessions = len(dates)
            exposed = set()
            for trade in trades:
                entry = self._parse_date(trade.get("entry_date"))
                exit_date = self._parse_date(trade.get("exit_date"))
                if entry and exit_date:
                    exposed.update(d for d in dates if entry <= d <= exit_date)
            held = len(exposed)

        if benchmark_return is None:
            method = "benchmark_unavailable"
        excess_return = total_return - benchmark_return if benchmark_return is not None else None
        allocation_effect = excess_return if excess_return is not None else 0.0
        selection_effect = interaction_effect = 0.0
        gross_timing = cost_effect = None
        initial = metrics.get("initial_capital")
        gross_pnl = metrics.get("gross_trading_pnl")
        fees = metrics.get("total_fees")
        if initial and gross_pnl is not None and fees is not None and benchmark_return is not None:
            gross_timing = gross_pnl / initial * 100 - benchmark_return
            cost_effect = -fees / initial * 100
            allocation_effect = gross_timing + cost_effect
            excess_return = allocation_effect
        avg_trade_return = sum(t.get("pnl_pct", 0) for t in trades) / len(trades) if trades else 0

        denominator: float | None
        if abs(total_return) > ZERO_RETURN_EPSILON:
            denominator = float(total_return)
        else:
            # Near-zero total return makes the percentage-of-return split
            # meaningless.  Surface this explicitly instead of dividing by 1
            # and silently inventing a 100% allocation_pct figure.
            denominator = None
            logger.warning(
                "Backtest %s has total_return=%.6f, treating as zero; "
                "attribution percentages will be reported as None.",
                backtest_id,
                total_return,
            )

        def _pct(value: float) -> float | None:
            if denominator is None or excess_return is None:
                return None
            return round(value / denominator * 100, 2)

        return {
            "backtest_id": backtest_id,
            "total_return": round(total_return, 2),
            "method": method,
            "benchmark_return": (
                round(benchmark_return, 2) if benchmark_return is not None else None
            ),
            "excess_return": round(excess_return, 2) if excess_return is not None else None,
            "attribution": {
                "allocation_effect": round(allocation_effect, 2),
                "gross_timing_effect": gross_timing,
                "cost_effect": cost_effect,
                "selection_effect": round(selection_effect, 2),
                "interaction_effect": round(interaction_effect, 2),
            },
            "summary": {
                "allocation_pct": _pct(allocation_effect),
                "selection_pct": _pct(selection_effect),
                "interaction_pct": _pct(interaction_effect),
                "in_market_pct": (
                    round(held / sessions * 100, 2) if sessions else (None if trades else 0.0)
                ),
                "avg_trade_return": round(avg_trade_return, 2),
            },
            "trade_stats": {
                "total_trades": len(trades),
                "winning_trades": sum(1 for t in trades if t.get("pnl_pct", 0) > 0),
                "losing_trades": sum(1 for t in trades if t.get("pnl_pct", 0) <= 0),
            },
        }
