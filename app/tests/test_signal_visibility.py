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
        db.add(PaperTradeAccount(id=uid, user_id=uid, name="simulation", cash=100, currency="USD"))
        db.flush()
        for owner, code in [(uid, f"P{uid}.US"), (None, f"S{uid}.US")]:
            db.add(ETFInfo(code=code, name=code, market="US", currency="USD"))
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
    assert set(rows) == {"S1.US", "S2.US"} | ({f"P{viewer}.US"} if viewer else set())
    assert not svc.get_signals_for_etf("P1.US")
    for code, row in rows.items():
        assert row["strategy_type"] == "rsi"
        assert row["strategy_family"] == "mean_reversion"
        if code.split(".")[0][-1] == str(viewer):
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
    expected = {"S1.US", "S2.US", f"P{account}.US"} if account in (1, 2) else set()
    assert set(calls) == expected


@pytest.mark.parametrize(
    ("link", "code", "side"),
    [
        ("P2.US", "P2.US", "BUY"),
        ("S2.US", "S1.US", "BUY"),
        ("P1.US", "P1.US", "SELL"),
        (None, "S1.US", "BUY"),
    ],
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


def test_only_pending_orders_in_the_selected_paper_account_can_change(mixed_signals):
    from app.models.trading import PaperTradeOrder

    db = mixed_signals
    svc = PaperTradingService(db)
    pending, filled = [
        PaperTradeOrder(
            account_id=2, instrument_code="P2.US", order_type="BUY", quantity=1, status=status
        )
        for status in ("pending", "filled")
    ]
    db.add_all([pending, filled])
    db.flush()
    assert not svc.cancel_order(pending.id, account_id=1)
    assert pending.status == "pending"
    assert not svc.cancel_order(filled.id, account_id=2)
    assert filled.status == "filled"
    assert svc.cancel_order(pending.id, account_id=2)
    assert pending.status == "cancelled"
    assert not svc.cancel_order(pending.id, account_id=2)


def test_zero_owner_is_not_an_unscoped_read(mixed_signals):
    svc = PaperTradingService(mixed_signals)
    assert svc.get_account(1, user_id=0) is None
    assert svc.get_accounts(user_id=0) == []


def test_zero_strength_does_not_get_default_allocation(mixed_signals, monkeypatch):
    db = mixed_signals
    svc = PaperTradingService(db)
    db.query(Signal).filter_by(etf_code="P1.US").one().strength = 0
    db.query(Signal).filter_by(etf_code="S1.US").one().strength = None
    db.flush()
    calls = []
    monkeypatch.setattr(svc, "_get_current_price", calls.append)
    monkeypatch.setattr(svc, "get_positions", lambda _: [])
    assert svc.auto_trade_from_signals(1, DAY) == []
    assert sorted(calls) == ["S1.US", "S2.US"]


def test_known_bad_anchor_also_blocks_explicit_link(mixed_signals, monkeypatch):
    from decimal import Decimal

    from app.models.etf import InstrumentDailyBar
    from app.services.paper_trading_service import PaperTradingError

    db = mixed_signals
    svc = PaperTradingService(db)
    sig = db.query(Signal).filter_by(etf_code="S1.US").one()
    db.get(ETFInfo, "S1.US").market = "CRYPTO"
    db.add(InstrumentDailyBar(etf_code="S1.US", trade_date=DAY, open=1, high=1, low=0, close=0))
    db.flush()
    monkeypatch.setattr(svc, "_get_provider", lambda _: pytest.fail("unexpected quote"))
    with pytest.raises(PaperTradingError, match="Signal unavailable"):
        svc.place_order(1, "S1.US", "BUY", Decimal("1"), signal_id=sig.id)


@pytest.mark.parametrize("side", ["BUY", "SELL"])
def test_automatic_simulation_skips_incompatible_quote_routes_before_network(
    mixed_signals, monkeypatch, side
):
    from app.models.trading import PaperTradePosition

    db = mixed_signals
    svc = PaperTradingService(db)
    # Simulate a mixed run without a broker, price request or live account.
    db.query(Signal).delete()
    sample = [
        ("000001.SZ", "A股", "STOCK"),
        ("600519.SH", "A股", "STOCK"),
        ("920001.BJ", "A股", "STOCK"),
        ("BTC.US", "CRYPTO", "CRYPTO"),
        ("ETH.US", "CRYPTO", "ETF"),
        ("MATIC.US", "US", "CRYPTO"),
        ("AAPL.US", "US", "STOCK"),
        ("SPY.US", "US", "ETF"),
        ("510300.SH", "A股", "ETF"),
        ("159915.SZ", "A股", "ETF"),
    ]
    strategy = db.query(StrategyConfig).first()
    for code, market, kind in sample:
        db.add(
            ETFInfo(
                code=code,
                market=market,
                instrument_type=kind,
                name=code,
                currency="USD" if market == "US" else "CNY",
            )
        )
        db.flush()
        db.add(
            Signal(
                strategy_id=strategy.id,
                etf_code=code,
                signal_type=side,
                trade_date=DAY,
                strength=80,
            )
        )
        db.add(PaperTradePosition(account_id=1, instrument_code=code, quantity=1, avg_cost=1))
    db.flush()
    calls = []
    monkeypatch.setattr(svc, "_get_current_price", calls.append)
    monkeypatch.setattr(svc, "get_positions", lambda _: [])
    monkeypatch.setattr(svc, "place_order", lambda _, code, *a, **kw: calls.append(code))
    svc.auto_trade_from_signals(1, DAY)
    assert sorted(calls) == ["AAPL.US", "SPY.US"]
    calls.clear()
    db.get(PaperTradeAccount, 1).currency = "CNY"
    db.flush()
    svc.auto_trade_from_signals(1, DAY)
    assert sorted(calls) == ["159915.SZ", "510300.SH"]


def test_latest_limits_after_visibility_with_ties_nulls_and_filters(mixed_signals):
    db = mixed_signals
    service = SignalService(db)
    rows = db.query(Signal).order_by(Signal.id).all()
    for row in rows:
        row.created_at = rows[-1].created_at
    db.flush()
    assert [r["id"] for r in service.get_latest_signals(limit=2, user_id=1)] == [
        rows[3].id,
        rows[1].id,
    ]
    rows[3].created_at = None
    db.flush()
    assert [r["id"] for r in service.get_signals(trade_date=DAY, limit=3, user_id=1)] == [
        rows[1].id,
        rows[0].id,
        rows[3].id,
    ]
    assert service.get_signals(etf_code="P2.US", user_id=1) == []
    assert [r["id"] for r in service.get_signals(strategy_id=rows[2].strategy_id)] == [rows[3].id]
