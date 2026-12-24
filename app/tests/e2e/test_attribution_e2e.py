"""End-to-end test for AttributionService.

Exercises single-instrument attribution on a seeded BacktestResult.
"""

from __future__ import annotations

import math

import pytest

from app.services.attribution_service import AttributionService

# ---------------------------------------------------------------------------
# Full timing attribution on a seeded backtest
# ---------------------------------------------------------------------------


def test_attribution_analyze_backtest_returns_documented_fields(db_session, backtest_result):
    """analyze_backtest returns a dict with the documented attribution fields."""
    svc = AttributionService(db_session)
    result = svc.analyze_backtest(backtest_result.id)

    # 1. No exception
    # 2. Output shape
    assert "error" not in result
    expected_top = {
        "backtest_id",
        "total_return",
        "benchmark_return",
        "excess_return",
        "attribution",
        "summary",
        "trade_stats",
    }
    assert expected_top.issubset(result.keys())
    assert isinstance(result["attribution"], dict)
    assert isinstance(result["summary"], dict)
    assert isinstance(result["trade_stats"], dict)

    # 3. Sanity: every numeric is finite
    for key in ("total_return", "benchmark_return", "excess_return"):
        v = result[key]
        assert isinstance(v, int | float)
        assert not math.isnan(v)
        assert not math.isinf(v)

    # Excess return = total - benchmark
    assert result["excess_return"] == pytest.approx(
        result["total_return"] - result["benchmark_return"], rel=1e-6
    )

    # 4. Attribution dict has all three effects
    expected_effects = {"allocation_effect", "selection_effect", "interaction_effect"}
    assert expected_effects.issubset(result["attribution"].keys())

    # Trade stats match the seeded trades (3 trades: 2 winners, 1 loser)
    stats = result["trade_stats"]
    assert stats["total_trades"] == 3
    assert stats["winning_trades"] == 2
    assert stats["losing_trades"] == 1


def test_attribution_unknown_backtest_returns_error(db_session):
    """A non-existent backtest_id should return an error dict, not raise."""
    svc = AttributionService(db_session)
    result = svc.analyze_backtest(99999)
    assert "error" in result
    assert "not found" in result["error"]


def test_attribution_empty_trades_returns_zero_effects(db_session, strategy_config):
    """A backtest with no trades should return zeroed-out attribution effects."""
    from app.models.etl import BacktestResult

    br = BacktestResult(
        user_id=strategy_config.user_id,
        strategy_id=strategy_config.id,
        start_date=__import__("datetime").date(2024, 1, 1),
        end_date=__import__("datetime").date(2024, 6, 30),
        metrics={
            "total_return": 5.0,
            "trading_days": 120,
        },
        trades=[],
        config_snapshot={"etf_code": "510300.SH"},
    )
    db_session.add(br)
    db_session.commit()

    svc = AttributionService(db_session)
    result = svc.analyze_backtest(br.id)
    assert result["attribution"]["allocation_effect"] == 0
    assert result["attribution"]["selection_effect"] == 0
    assert result["attribution"]["interaction_effect"] == 0
    assert result["summary"]["in_market_pct"] == 0.0
    assert result["trade_stats"]["total_trades"] == 0


def test_attribution_in_market_pct_matches_actual_time_in_market(db_session, backtest_result):
    """in_market_pct should reflect the fraction of days actually in positions."""
    svc = AttributionService(db_session)
    result = svc.analyze_backtest(backtest_result.id)

    # Business dates in Feb 1–15, Mar 1–10 and Apr 1–20 are 11 + 6 + 15.
    assert result["summary"]["in_market_pct"] == pytest.approx(26.67, abs=0.01)
    assert result["method"] == "reconstructed_timing"
    assert result["attribution"]["allocation_effect"] == result["excess_return"]
    assert result["attribution"]["selection_effect"] == 0
    assert result["attribution"]["interaction_effect"] == 0


def test_saved_execution_reconciles_timing_and_fees(db_session, strategy_config, monkeypatch):
    import pandas as pd

    from app.schemas.attribution import AttributionResponse
    from app.schemas.backtest import BacktestResponse
    from app.services import backtest_engine as engine
    from app.services.backtest_service import BacktestService

    frame = pd.DataFrame(
        {
            "trade_date": pd.bdate_range("2024-01-04", periods=3).date,
            "open": [100, 100, 115],
            "adj_close": [100, 120, 110],
            "close": [100, 120, 110],
        }
    )
    monkeypatch.setattr(engine, "_load_bars", lambda *a: frame)
    monkeypatch.setattr(engine, "get_strategy_signals", lambda *a: pd.Series([1, 0, 0]))
    service = BacktestService(db_session)
    user_id = strategy_config.user_id
    result = service.run_backtest(
        strategy_config.id,
        "ABC.US",
        "test",
        {},
        frame.trade_date.min(),
        frame.trade_date.max(),
        initial_capital=10000,
        commission_rate=0.01,
        slippage_rate=0,
        user_id=user_id,
    )
    saved = BacktestResponse.model_validate(result)
    detail = BacktestResponse.model_validate(service.get_backtest(saved.id, user_id=user_id))
    assert service.get_backtests(user_id=user_id)[0]["etf_code"] == "ABC.US"
    assert saved.trades == detail.trades
    assert len(detail.daily_nav) == 3 and detail.daily_nav == saved.daily_nav
    assert len(detail.signals) == 2 and detail.signals == saved.signals
    assert detail.config_snapshot == saved.config_snapshot
    assert "_daily_nav" not in detail.config_snapshot
    assert saved.metrics["market"] == "us"
    analysis = AttributionService(db_session)
    assert "error" in analysis.analyze_backtest(saved.id, user_id=user_id + 1)
    report = AttributionResponse.model_validate(
        analysis.analyze_backtest(saved.id, user_id=user_id)
    )
    assert report.method == "single_instrument_timing"
    assert report.benchmark_return == 10
    assert report.summary.in_market_pct == pytest.approx(66.67)
    detail = report.attribution
    assert detail.gross_timing_effect == pytest.approx(10 / 1.01 - 10)
    assert detail.cost_effect == pytest.approx(-2.1 / 1.01)
    assert detail.gross_timing_effect + detail.cost_effect == pytest.approx(
        report.excess_return, abs=0.005
    )
    assert report.excess_return == pytest.approx(report.total_return - report.benchmark_return)
