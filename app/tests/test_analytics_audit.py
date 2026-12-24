"""Deterministic accounting and calendar regressions for the analytics audit."""

from datetime import date, timedelta

import pandas as pd
import pytest

from app.services import backtest_engine as engine
from app.services.risk_analysis_service import RiskAnalysisService


def bars(closes, opens):
    return pd.DataFrame(
        {
            "trade_date": pd.date_range("2024-01-01", periods=len(closes)).date,
            "open": opens,
            "close": closes,
            "adj_close": closes,
            "high": closes,
            "low": opens,
            "volume": 1000,
            "amount": 10000,
        }
    )


def simulate(frame, signals, **kwargs):
    options = {
        "initial_capital": 10000.0,
        "commission_rate": 0.01,
        "slippage_rate": 0.01,
        "position_size": 1.0,
        "holding_period": 5,
        "execution_price_model": "open",
        "market": "other",
        "apply_friction": False,
    }
    return engine._simulate(frame, pd.Series(signals), **{**options, **kwargs})


@pytest.mark.parametrize("model", ["open", "next_open"])
def test_last_bar_fill_liquidation_and_unfillable_last_signal(model):
    frame = bars([100, 120], [100, 100])
    result = simulate(frame, [1, 0], execution_price_model=model)
    assert [d["nav"] for d in result.daily_nav] == [10000, 12000]
    assert result.metrics["total_return"] == 20
    assert result.trades[0].entry_date == frame.trade_date.iloc[1]
    assert result.trades[0].pnl == 2000
    assert result.daily_nav[-1]["cash"] == 12000
    assert result.daily_nav[-1]["shares"] == 0
    assert [s["type"] for s in result.signals] == ["BUY", "SELL"]
    assert not simulate(frame, [0, 1], execution_price_model=model).trades


def test_both_fees_reconcile_to_nav_for_exit_and_forced_sale():
    result = simulate(bars([100] * 4, [100] * 4), [1, -1, 1, 0], apply_friction=True)
    assert len(result.trades) == 2
    assert result.daily_nav[1]["nav"] == pytest.approx(10000 / 1.02)
    capital = 10000
    for trade in result.trades:
        assert trade.pnl_pct == pytest.approx(0.98 / 1.02 - 1)
        capital += trade.pnl
    assert capital == pytest.approx(result.daily_nav[-1]["nav"])
    assert capital == pytest.approx(10000 - sum(s["fee"] for s in result.signals))
    assert result.metrics["win_rate"] == 0


def test_portfolio_keeps_late_missing_and_failed_allocations(monkeypatch):
    def load(code, *args):
        if code == "Z":
            return pd.DataFrame()
        frame = bars([100, 110, 110, 110], [100] * 4)
        return frame.drop(index=2 if code == "A" else 0)

    monkeypatch.setattr(engine, "_load_bars", load)
    monkeypatch.setattr(engine, "get_strategy_signals", lambda *args: pd.Series([1, 0, 0]))
    result = engine.run_backtest(
        "",
        "test",
        {},
        date(2024, 1, 1),
        date(2024, 1, 4),
        etf_codes=["A", "B", "Z", "A"],
        initial_capital=15000,
        apply_friction=False,
    )
    assert [d["nav"] for d in result.daily_nav] == [15000, 15500, 16000, 16000]
    assert result.daily_nav[0]["uninvested_codes"] == ["B", "Z"]
    assert result.daily_nav[2]["carried_codes"] == ["A"]
    assert result.metrics["failed_codes"] == ["Z"]
    assert result.metrics["universe_size"] == 3
    assert result.metrics["total_return"] == 6.67


def test_walk_forward_expands_without_duplicate_tests(monkeypatch):
    def evaluate(*, db, start_date, end_date, params):
        result = engine.BacktestResult()
        result.metrics = {"sharpe_ratio": params["score"]}
        return result

    monkeypatch.setattr(engine, "run_backtest", evaluate)
    config = {
        "start_date": date(2024, 1, 1),
        "end_date": date(2024, 1, 31),
        "param_grid": [{"score": 1}, {"score": 2}],
    }
    result = engine.run_walk_forward(config)
    previous = None
    for fold in result["folds"]:
        assert fold["train_start"] == "2024-01-01"
        if previous:
            assert fold["train_end"] == previous
        assert date.fromisoformat(fold["train_end"]) + timedelta(days=1) == date.fromisoformat(
            fold["test_start"]
        )
        previous = fold["test_end"]
        assert fold["chosen_params"] == {"score": 2}
    assert previous == "2024-01-31"
    assert result["search_count"] == 6


def test_weight_scale_invariance_and_drawdown_from_initial_equity(monkeypatch):
    risk = RiskAnalysisService(None)
    monkeypatch.setattr(
        risk,
        "_load_returns",
        lambda *a, **kw: pd.DataFrame(
            {
                "A": [-0.3, 0.25, 0.01],
                "B": [-0.1, 0.25, 0.02],
            }
        ),
    )
    result = risk.analyze_portfolio(["A", "B"], [50, 50])
    assert result == risk.analyze_portfolio(["A", "B"], [0.5, 0.5])
    assert result["max_drawdown_pct"] == -20
    assert sum(result["volatility_contribution_pct"].values()) == pytest.approx(
        result["annualized_volatility_pct"],
        abs=0.011,
    )
    assert "error" in risk.analyze_portfolio(["A", "B"], [0, 0])


def test_signal_cutoff_keeps_last_complete_bar(monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from app.services import strategy_engine as strategy

    class Recorder:
        def bars_needed(self):
            return 2

        def generate(self, df):
            return SimpleNamespace(
                signal_type="BUY", strength=100, metadata={"close": df.iloc[-1]["close"]}
            )

    monkeypatch.setattr(strategy.StrategyRegistry, "get", lambda name: lambda *a, **k: Recorder())
    frame = bars([10, 20, 30, 40], [10, 20, 30, 40])
    monkeypatch.setattr(strategy, "_fetch_bars", lambda *a: frame.copy())
    for hour, expected in [(1, 20), (8, 30)]:
        result = strategy.run_strategy_on_instrument(
            None,
            "ABC.SH",
            "record",
            {},
            date(2024, 1, 3),
            decision_time=datetime(2024, 1, 3, hour, tzinfo=UTC),
        )
        assert result[0]["metadata"]["close"] == expected
        assert result[0]["metadata"]["as_of_date"] == f"2024-01-0{expected // 10}"
    frame = frame.head(2)
    result = strategy.run_strategy_on_instrument(
        None,
        "ABC.SH",
        "record",
        {},
        date(2024, 1, 3),
        decision_time=datetime(2024, 1, 3, 1, tzinfo=UTC),
    )
    assert result[0]["metadata"]["as_of_date"] == "2024-01-02"


def test_split_atr_and_strategy_bars_on_consistent_basis(monkeypatch):
    from app.data.indicators.calculator import calculate_single_etf
    from app.services import strategy_engine as strategy

    close = [100] * 10 + [50] * 10
    frame = bars(close, close)
    frame["adj_factor"] = [1] * 10 + [2] * 10
    frame["adj_close"] = frame.close * frame.adj_factor
    frame["high"] = frame.close * 1.01
    frame["low"] = frame.close * 0.99
    result = calculate_single_etf("ABC", frame)
    assert (result.close == 50).all()
    assert result.atr14.iloc[-1] == pytest.approx(1)
    monkeypatch.setattr(strategy.price_repository, "get_bars", lambda *a, **kw: frame)
    monkeypatch.setattr(strategy.price_repository, "is_before_list_date", lambda *a: False)
    series = strategy._fetch_bars(None, "ABC", frame.trade_date.min(), frame.trade_date.max())
    assert (series.high / series.close == 1.01).all()
    assert series.raw_close.tolist() == close
    assert frame.close.tolist() == close


def test_market_costs_and_foreign_currency(monkeypatch, db_session):
    from app.models.etf import ETFInfo

    for code, market, kind, currency in [
        ("X.US", "US", "STOCK", "USD"),
        ("Y", "CRYPTO", "CRYPTO", "USDT"),
        ("F.SH", "A股", "ETF", "CNY"),
        ("S.SH", "A股", "STOCK", "CNY"),
    ]:
        db_session.add(
            ETFInfo(code=code, market=market, instrument_type=kind, currency=currency, name=code)
        )
    db_session.commit()
    monkeypatch.setattr(engine, "_load_bars", lambda *a: bars([100, 100], [100, 100]))
    monkeypatch.setattr(engine, "get_strategy_signals", lambda *a: pd.Series([1, 0]))

    def run(code="", **kwargs):
        return engine.run_backtest(
            code,
            "record",
            {},
            date(2024, 1, 1),
            date(2024, 1, 2),
            db=db_session,
            initial_capital=10000,
            **kwargs,
        ).metrics

    assert run("X.US")["annualization_factor"] == 252
    assert run("Y")["annualization_factor"] == 365
    assert run("Y")["base_currency"] == "USDT"
    assert run("F.SH")["total_fees"] < run("S.SH")["total_fees"]
    assert run("S.SH", slippage_rate=0.01)["total_fees"] > run("S.SH")["total_fees"]
    assert run("S.SH", commission_rate=0.01)["total_fees"] > run("S.SH")["total_fees"]
    mixed = run(etf_codes=["X.US", "Y"])
    assert mixed["market"] == "mixed"
    assert mixed["base_currency"] is None
    assert mixed["annualization_factor"] == 365
