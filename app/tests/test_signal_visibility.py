"""Shared outputs must not grant access to private signals or strategy inputs."""

from datetime import date

import pytest

from app.models.etf import ETFInfo
from app.models.etl import Signal, StrategyConfig
from app.models.trading import PaperTradeAccount
from app.services.paper_trading_service import PaperTradingService
from app.services.signal_service import SignalService

DAY = date(2026, 12, 25)


@pytest.fixture
def mixed_signals(db_session):
    db = db_session
    for uid in (1, 2):
        config = StrategyConfig(user_id=uid, name=f"personal-{uid}", strategy_type="rsi")
        db.add(config)
        db.add(PaperTradeAccount(id=uid, user_id=uid, name="simulation", cash=100))
        db.flush()
        for owner, code in [(uid, f"P{uid}"), (None, f"S{uid}")]:
            db.add(ETFInfo(code=code, name=code, market="US"))
            db.flush()
            db.add(
                Signal(
                    strategy_id=config.id,
                    user_id=owner,
                    etf_code=code,
                    trade_date=DAY,
                    signal_type="BUY",
                    strength=80,
                    extra_data={"period": 12, "as_of_date": DAY.isoformat(), "stale": False},
                )
            )
    db.add(PaperTradeAccount(id=3, user_id=1, name="old", cash=100, status="archived"))
    db.flush()
    return db


@pytest.mark.parametrize("viewer", [None, 1, 2])
def test_private_signals_and_shared_configuration(mixed_signals, viewer):
    svc = SignalService(mixed_signals)
    rows = {r["etf_code"]: r for r in svc.get_latest_signals(user_id=viewer)}
    assert set(rows) == {"S1", "S2"} | ({f"P{viewer}"} if viewer else set())
    assert not svc.get_signals_for_etf("P1")
    for code, row in rows.items():
        assert row["strategy_type"] == "rsi"
        assert row["strategy_family"] == "mean_reversion"
        if code[-1] == str(viewer):
            assert row["strategy_name"] == f"personal-{viewer}"
            assert row["extra_data"]["period"] == 12
        else:
            assert row["strategy_name"] is None
            assert row["extra_data"] == {"as_of_date": DAY.isoformat(), "stale": False}


@pytest.mark.parametrize("account", [1, 2, 3, 4])
def test_paper_filters_before_quotes(mixed_signals, monkeypatch, account):
    svc = PaperTradingService(mixed_signals)
    calls = []
    monkeypatch.setattr(svc, "_get_current_price", calls.append)
    monkeypatch.setattr(svc, "get_positions", lambda _: [])
    monkeypatch.setattr(svc, "place_order", lambda *a, **kw: pytest.fail("unexpected order"))
    assert svc.auto_trade_from_signals(account, DAY) == []
    expected = {"S1", "S2", f"P{account}"} if account in (1, 2) else set()
    assert set(calls) == expected


@pytest.mark.parametrize(
    ("link", "code", "side"),
    [("P2", "P2", "BUY"), ("S2", "S1", "BUY"), ("P1", "P1", "SELL"), (None, "S1", "BUY")],
)
def test_manual_paper_order_validates_signal_before_quote(
    mixed_signals, monkeypatch, link, code, side
):
    from decimal import Decimal

    from app.services.paper_trading_service import PaperTradingError

    db = mixed_signals
    svc = PaperTradingService(db)
    monkeypatch.setattr(svc, "_get_provider", lambda _: pytest.fail("unexpected quote"))
    sig_id = db.query(Signal).filter_by(etf_code=link).one().id if link else 999
    with pytest.raises(PaperTradingError, match="Signal unavailable"):
        svc.place_order(1, code, side, Decimal(1), signal_id=sig_id)
