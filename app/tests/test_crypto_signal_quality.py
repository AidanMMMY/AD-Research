"""Protect signal generation and reads without rewriting historical evidence."""

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.models.etf import ETFInfo, InstrumentDailyBar
from app.models.etl import Signal, StrategyConfig
from app.services import strategy_engine as engine
from app.services.signal_service import SignalService

DAY = date(2026, 12, 26)
NOW = datetime(2026, 12, 27, 1, tzinfo=UTC)


def seed(db, code, *, day=DAY, market="CRYPTO", changes=None):
    db.add(ETFInfo(code=code, name=code, market=market))
    db.flush()
    for lag in range(3):
        values = {"open": 2, "high": 3, "low": 1, "close": 2, "volume": 500, "amount": 1000}
        values.update((changes or {}).get(lag, {}))
        db.add(InstrumentDailyBar(etf_code=code, trade_date=day - timedelta(days=lag), **values))
    db.flush()


@pytest.fixture
def called(monkeypatch):
    calls = []

    class Capture:
        family = "cross_sectional"

        def bars_needed(self):
            return 2

        def generate(self, df):
            calls.append(df)
            return SimpleNamespace(signal_type="BUY", strength=50, metadata={})

        def generate_universe(self, df, trade_date):
            calls.append(df)
            return [{"etf_code": code, "type": "BUY"} for code in df.etf_code.unique()]

    monkeypatch.setattr(engine.StrategyRegistry, "get", lambda key: lambda *a, **kw: Capture())
    return calls


def single(db, code, day=DAY, now=NOW):
    return engine.run_strategy_on_instrument(db, code, "test", {}, day, decision_time=now)


@pytest.mark.parametrize(
    "change",
    [
        {"close": 0},
        {"low": 0},
        {"open": None},
        {"high": 1},
        {"is_synthetic": True},
    ],
)
def test_invalid_crypto_bar_inside_window_is_not_skipped_over(db_session, called, change):
    seed(db_session, "OTHER.US", changes={1: change})
    assert single(db_session, "OTHER.US") == []
    assert not called


def test_completed_utc_close_and_only_observable_bars_matter(db_session, called):
    seed(db_session, "BTC.US", changes={0: {"close": 0}})
    result = single(db_session, "BTC.US", now=datetime(2026, 12, 26, 23, 59, tzinfo=UTC))
    assert result[0]["metadata"]["as_of_date"] == "2026-12-25"
    assert single(db_session, "BTC.US") == []
    assert len(called) == 1


def test_delayed_or_retired_crypto_is_not_a_current_signal(db_session, called):
    seed(db_session, "BONK.US", day=DAY - timedelta(days=1))
    seed(db_session, "MATIC.US", day=date(2024, 9, 11))
    assert single(db_session, "BONK.US") == []
    assert single(db_session, "MATIC.US", date(2024, 9, 11)) == []
    assert single(db_session, "MATIC.US", date(2024, 9, 10))
    assert len(called) == 1


def test_rank_only_on_valid_peers_preserves_us_stock_calendar(db_session, called):
    seed(db_session, "PEPE.US", changes={0: {"low": 0}})
    seed(db_session, "BONK.US", day=DAY - timedelta(days=1))
    seed(db_session, "BTC.US")
    seed(db_session, "NASDAQ.US", day=date(2026, 12, 24), market="US")
    result = engine.run_strategy_on_universe(
        db_session,
        ["PEPE.US", "BONK.US", "BTC.US", "NASDAQ.US"],
        "test",
        {},
        DAY,
        decision_time=NOW,
    )
    assert set(called[0].etf_code) == {"BTC.US", "NASDAQ.US"}
    assert {r["etf_code"] for r in result} == {"BTC.US", "NASDAQ.US"}


def test_historical_reads_use_evidence_day_before_limit_without_deletion(db_session):
    db = db_session
    seed(db, "PEPE.US", changes={1: {"low": 0}})
    seed(db, "STOCK.US", market="US", changes={1: {"low": 0}})
    config = StrategyConfig(user_id=1, name="test", strategy_type="test")
    db.add(config)
    db.flush()
    for i, (code, owner, anchor) in enumerate(
        [
            ("STOCK.US", None, "2026-12-25"),
            ("PEPE.US", None, "2026-12-24"),
            ("PEPE.US", 2, "2026-12-26"),
            ("PEPE.US", None, "2026-12-25"),
        ]
    ):
        db.add(
            Signal(
                strategy_id=config.id,
                user_id=owner,
                etf_code=code,
                trade_date=DAY + timedelta(days=i),
                signal_type="BUY",
                extra_data={"as_of_date": anchor, "stale": True},
                created_at=NOW + timedelta(days=i),
            )
        )
    db.flush()
    svc = SignalService(db)
    assert svc.get_latest_signals(limit=1, user_id=1)[0]["extra_data"]["as_of_date"] == "2026-12-24"
    assert len(svc.get_signals(etf_code="PEPE.US", user_id=1)) == 1
    assert len(svc.get_signals(user_id=2)) == 3
    assert db.query(Signal).count() == 4


def test_paper_path_rejects_invalid_anchor_before_quote_or_order(db_session, monkeypatch):
    from decimal import Decimal

    from app.services.paper_trading_service import PaperTradingService

    db = db_session
    seed(db, "PEPE.US", changes={1: {"close": 0}})
    config = StrategyConfig(user_id=1, name="test", strategy_type="test")
    db.add(config)
    db.flush()
    db.add(
        Signal(
            strategy_id=config.id,
            etf_code="PEPE.US",
            trade_date=DAY,
            signal_type="BUY",
            extra_data={"as_of_date": "2026-12-25"},
        )
    )
    db.flush()
    svc = PaperTradingService(db)
    monkeypatch.setattr(svc, "get_account", lambda _: SimpleNamespace(user_id=1, cash=Decimal(100)))
    monkeypatch.setattr(svc, "get_positions", lambda _: [])
    monkeypatch.setattr(svc, "_get_current_price", lambda _: pytest.fail("unexpected quote"))
    monkeypatch.setattr(svc, "place_order", lambda *a, **kw: pytest.fail("unexpected order"))
    assert svc.auto_trade_from_signals(1, DAY) == []


def test_historical_anchors_missing_or_malformed_are_not_invented(db_session):
    db = db_session
    seed(db, "BTC.US", changes={0: {"low": 0}})
    config = StrategyConfig(user_id=1, name="test", strategy_type="test")
    db.add(config)
    db.flush()
    for i, meta in enumerate([None, {}, {"as_of_date": "invalid"}, {"as_of_date": "2026-12-26"}]):
        db.add(
            Signal(
                strategy_id=config.id,
                etf_code="BTC.US",
                trade_date=DAY + timedelta(days=i),
                signal_type="HOLD",
                extra_data=meta,
                created_at=NOW,
            )
        )
    db.flush()
    svc = SignalService(db)
    result = svc.get_latest_signals(limit=2, user_id=1)
    assert [r["trade_date"] for r in result] == ["2026-12-28", "2026-12-27"]
    assert len(svc.get_latest_signals(limit=10, user_id=1)) == 3
