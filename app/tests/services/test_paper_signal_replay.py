"""Orders linked to a signal must be idempotent per simulated account."""

from datetime import date
from decimal import Decimal
from unittest.mock import Mock

import pandas as pd
import pytest

from app.models.etf import ETFInfo
from app.models.etl import Signal, StrategyConfig
from app.models.trading import PaperTradeAccount, PaperTradeOrder, PaperTradePosition
from app.services.paper_trading_service import PaperTradingError, PaperTradingService

DAY = date(2026, 12, 27)
CODE = "ACME.US"


@pytest.fixture
def replay(db_session, monkeypatch):
    db = db_session
    db.add(ETFInfo(code=CODE, name="Sim", market="US", currency="USD", instrument_type="STOCK"))
    strategy = StrategyConfig(user_id=1, name="test", strategy_type="rsi")
    db.add(strategy)
    from datetime import UTC, datetime

    from app.models.user import User

    for uid in (1, 2):
        db.add(User(id=uid, username=f"paper{uid}", password_hash="unused"))
        db.add(
            PaperTradeAccount(
                id=uid,
                user_id=uid,
                name="test",
                cash=1000,
                currency="USD",
                scheduled_since=datetime.now(UTC),
            )
        )
    db.flush()
    signal = Signal(
        strategy_id=strategy.id, etf_code=CODE, signal_type="BUY", strength=50, trade_date=DAY
    )
    db.add(signal)
    db.commit()
    provider = Mock()
    provider.fetch_realtime_quotes.return_value = pd.DataFrame([{"etf_code": CODE, "price": 10}])
    monkeypatch.setattr(PaperTradingService, "_get_provider", lambda *_: provider)
    return PaperTradingService(db), signal.id, provider


def test_api_then_scheduler_same_signal_has_no_duplicate_quote_or_fill(replay):
    svc, sid, provider = replay
    svc.place_order(1, CODE, "BUY", Decimal(1), signal_id=sid)
    provider.reset_mock()
    assert not svc.auto_trade_from_signals(1, DAY)
    with pytest.raises(PaperTradingError, match="信号"):
        svc.place_order(1, CODE, "BUY", Decimal(1), signal_id=sid)
    provider.fetch_realtime_quotes.assert_not_called()
    assert svc.get_account(1).cash == 990
    assert len(svc.auto_trade_from_signals(2, DAY)) == 1
    assert svc.get_account(2).cash == 950
    assert svc.db.query(PaperTradeOrder).count() == 2


@pytest.mark.parametrize("status,expected", [("pending", 0), ("cancelled", 1), ("rejected", 1)])
def test_eligible_after_unfilled_terminal_state_only(replay, status, expected):
    svc, sid, provider = replay
    svc.db.add(
        PaperTradeOrder(
            account_id=1,
            instrument_code=CODE,
            order_type="BUY",
            quantity=1,
            status=status,
            signal_id=sid,
        )
    )
    svc.db.commit()
    assert len(svc.auto_trade_from_signals(1, DAY)) == expected
    if not expected:
        provider.fetch_realtime_quotes.assert_not_called()


def test_recheck_signal_visibility_after_quote(replay):
    svc, sid, provider = replay

    def withdraw(_):
        svc.db.get(Signal, sid).user_id = 2
        svc.db.commit()
        return pd.DataFrame([{"etf_code": CODE, "price": 5}])

    provider.fetch_realtime_quotes.side_effect = withdraw
    with pytest.raises(PaperTradingError, match="Signal unavailable"):
        svc.place_order(1, CODE, "BUY", Decimal(1), signal_id=sid)
    assert svc.get_account(1).cash == 1000
    assert not svc.db.query(PaperTradeOrder).count()


def test_rejecting_sale_does_not_leave_empty_position_or_block_next_order(replay):
    svc, _, _ = replay
    with pytest.raises(PaperTradingError, match="Insufficient position"):
        svc.place_order(1, CODE, "SELL", Decimal(1))
    assert svc.db.query(PaperTradePosition).count() == 0
    svc.place_order(1, CODE, "BUY", Decimal(1))
    svc.place_order(1, CODE, "BUY", Decimal(1))
    assert svc.db.query(PaperTradeOrder).count() == 2
    assert svc.db.query(PaperTradePosition).one().quantity == 2


def test_scheduler_waits_on_quotes_outside_database_and_skips_unpriceable_assets(replay):
    svc, _, provider = replay
    svc.place_order(1, CODE, "BUY", Decimal(1))
    state = []

    def quote(codes):
        state.append((codes, svc.db.in_transaction()))
        return pd.DataFrame([{"etf_code": CODE, "price": 10}])

    svc.db.rollback()
    provider.fetch_realtime_quotes.side_effect = quote
    orders = svc.auto_trade_from_signals(1, DAY, scheduler_lease=Mock())
    assert len(orders) == 1
    assert orders[0].quantity == 5
    assert state == [([CODE], False)] * 3
    assert not svc.db.dirty

    svc.place_order(2, CODE, "BUY", Decimal(1))
    svc.db.rollback()
    provider.reset_mock()
    provider.fetch_realtime_quotes.side_effect = TimeoutError()
    assert not svc.auto_trade_from_signals(2, DAY, scheduler_lease=Mock())
    provider.fetch_realtime_quotes.assert_called_once_with([CODE])
    assert not svc.db.in_transaction()


def test_scheduler_cannot_discard_work_from_an_existing_session(replay):
    svc, sid, provider = replay
    svc.db.get(Signal, sid).strength = 10
    with pytest.raises(RuntimeError, match="fresh"):
        svc.auto_trade_from_signals(1, DAY, scheduler_lease=Mock())
    provider.fetch_realtime_quotes.assert_not_called()
    assert svc.db.get(Signal, sid).strength == 10


def test_recheck_stale_account_balance_and_position_before_fill(replay):
    svc, _, provider = replay
    svc.place_order(1, CODE, "BUY", Decimal(1))
    account = svc.get_account(1)
    position = svc.db.query(PaperTradePosition).one()
    assert account.cash == 990 and position.quantity == 1

    # Simulate a newer database state without refreshing the identity map.
    svc.db.query(PaperTradeAccount).filter_by(id=1).update({"cash": 5}, synchronize_session=False)
    svc.db.query(PaperTradePosition).filter_by(account_id=1).update(
        {"quantity": 0}, synchronize_session=False
    )
    assert account.cash == 990 and position.quantity == 1
    with pytest.raises(PaperTradingError, match="Insufficient cash"):
        svc.place_order(1, CODE, "BUY", Decimal(1))
    with pytest.raises(PaperTradingError, match="Insufficient position"):
        svc.place_order(1, CODE, "SELL", Decimal(1))
    assert svc.db.query(PaperTradeOrder).count() == 1
    assert provider.fetch_realtime_quotes.call_count == 3


def test_scheduler_sell_releases_reads_and_rechecks_account(replay):
    svc, sid, provider = replay
    svc.place_order(1, CODE, "BUY", Decimal(1))
    svc.db.get(Signal, sid).signal_type = "SELL"
    svc.db.commit()
    calls = []

    def quote(codes):
        calls.append((codes, svc.db.in_transaction()))
        svc.db.get(PaperTradeAccount, 1).status = "archived"
        svc.db.commit()
        return pd.DataFrame([{"etf_code": CODE, "price": 10}])

    provider.fetch_realtime_quotes.side_effect = quote
    assert not svc.auto_trade_from_signals(1, DAY, scheduler_lease=Mock())
    assert calls == [([CODE], False)]
    assert svc.db.query(PaperTradePosition).one().quantity == 1
    assert svc.db.query(PaperTradeOrder).count() == 1


def test_scheduled_progress_renews_own_lock_only(monkeypatch):
    from app.core import paper_trade_lease as jobs

    redis = jobs.get_redis_client()
    key = "lock:paper_trade_auto"
    tick = [10.0]
    monkeypatch.setattr(jobs, "monotonic", lambda: tick[0])
    with jobs.paper_trade_lease() as lease:
        assert lease is not None
        assert not redis.set(key, "other", ex=5, nx=True)
        redis.expire(key, 20)
        tick[0] += 290
        lease.checkpoint()
        assert redis.ttl(key) <= 20
        tick[0] += 11
        lease.checkpoint()
        assert 1795 <= redis.ttl(key) <= 1800
    assert not redis.exists(key)


def test_lost_scheduler_lease_during_final_quote_cannot_fill_or_remove_new_lock(replay):
    from app.core import paper_trade_lease as jobs

    svc, _, provider = replay
    redis = jobs.get_redis_client()
    key = "lock:paper_trade_auto"
    quotes = pd.DataFrame([{"etf_code": CODE, "price": 10}])

    def late_quote(_):
        if provider.fetch_realtime_quotes.call_count == 2:
            redis.set(key, "replacement", ex=45)
        return quotes

    svc.db.rollback()
    provider.fetch_realtime_quotes.side_effect = late_quote
    with jobs.paper_trade_lease() as lease, pytest.raises(jobs.PaperLeaseLost):
        svc.auto_trade_from_signals(1, DAY, scheduler_lease=lease)
    assert redis.get(key) == "replacement"
    assert 0 < redis.ttl(key) <= 45
    assert svc.get_account(1).cash == 1000
    assert svc.db.query(PaperTradeOrder).count() == 0


def test_run_progress_separates_invalid_sizing_from_fills_and_never_logs_symbols(replay, capsys):
    import json

    from app.core.paper_progress import PaperRunProgress

    svc, _, provider = replay
    svc.db.rollback()
    with PaperRunProgress() as monitor:
        svc.progress = monitor
        assert len(svc.auto_trade_from_signals(1, DAY, scheduler_lease=Mock())) == 1
        svc.db.rollback()
        provider.fetch_realtime_quotes.side_effect = TimeoutError("sensitive details")
        assert svc.auto_trade_from_signals(2, DAY, scheduler_lease=Mock()) == []
    reports = [
        json.loads(line.split(" ", 1)[1])
        for line in capsys.readouterr().out.splitlines()
        if line.startswith("[paper-progress] ")
    ]
    assert [item["state"] for item in reports] == ["started", "partial"]
    assert reports[0]["run"] == reports[-1]["run"]
    assert CODE not in str(reports) and "sensitive details" not in str(reports)
    last = reports[-1]
    assert last["counts"]["selected"] == 2
    assert last["counts"]["filled"] == 1
    assert last["counts"]["missing_price"] == 1
    assert last["quotes"]["sizing.us"]["calls"] == 2
    assert last["quotes"]["sizing.us"]["errors"] == 1
    assert last["quotes"]["execution.us"]["priced"] == 1
    assert provider.fetch_realtime_quotes.call_count == 3


def test_progress_periodic_and_lease_loss_never_become_success(replay, monkeypatch, capsys):
    import json

    from app.core import paper_progress as monitor
    from app.core.paper_trade_lease import PaperLeaseLost

    svc, _, provider = replay
    tick = [0.0]
    monkeypatch.setattr(monitor, "monotonic", lambda: tick[0])

    def delayed(codes):
        tick[0] += 32
        return pd.DataFrame([{"etf_code": codes[0], "price": 10}])

    provider.fetch_realtime_quotes.side_effect = delayed
    lease = Mock()
    lease.checkpoint.side_effect = [None, PaperLeaseLost("sensitive")]
    svc.db.rollback()
    with pytest.raises(PaperLeaseLost), monitor.PaperRunProgress() as reporter:
        svc.progress = reporter
        svc.auto_trade_from_signals(1, DAY, scheduler_lease=lease)
    reports = [
        json.loads(line.split(" ", 1)[1])
        for line in capsys.readouterr().out.splitlines()
        if line.startswith("[paper-progress] ")
    ]
    assert [item["state"] for item in reports] == ["started", "running", "lease_lost"]
    assert reports[-1]["quotes"]["execution.us"]["ms"] == 32000
    assert not reports[-1]["counts"].get("filled")
    assert not svc.db.query(PaperTradeOrder).count()


def test_partial_valuation_and_no_order_are_distinct_from_execution(replay, capsys):
    import json

    from app.core.paper_progress import PaperRunProgress

    svc, _, provider = replay
    svc.place_order(1, CODE, "BUY", Decimal(1))
    assert "[paper-progress]" not in capsys.readouterr().out
    svc.db.rollback()
    provider.fetch_realtime_quotes.side_effect = [
        pd.DataFrame([{"etf_code": CODE, "price": 10}]),
        pd.DataFrame(),
        pd.DataFrame([{"etf_code": CODE, "price": 10}]),
    ]
    with PaperRunProgress() as report:
        svc.progress = report
        assert len(svc.auto_trade_from_signals(1, DAY, scheduler_lease=Mock())) == 1
    final = json.loads(capsys.readouterr().out.splitlines()[-1].split(" ", 1)[1])
    assert final["state"] == "partial"
    assert final["counts"]["filled"] == 1
    assert final["quotes"]["valuation.us"]["missing"] == 1
    assert not final["quotes"]["valuation.us"]["errors"]
    assert final["quotes"]["execution.us"]["priced"] == 1


def test_progress_output_unavailable_does_not_cancel_batch(replay, monkeypatch):
    from app.core import paper_progress as monitor

    svc, _, _ = replay
    svc.db.rollback()
    monkeypatch.setattr(monitor, "print", Mock(side_effect=BrokenPipeError()), raising=False)
    with monitor.PaperRunProgress() as report:
        svc.progress = report
        assert len(svc.auto_trade_from_signals(1, DAY, scheduler_lease=Mock())) == 1


@pytest.mark.parametrize("expire_call", [1, 2])
def test_scheduler_budget_stops_after_sizing_or_execution_without_filling(
    replay, monkeypatch, capsys, expire_call
):
    from app.core import paper_trade_lease as jobs
    from app.core.paper_progress import PaperRunProgress

    svc, _, provider = replay
    tick = [0.0]
    monkeypatch.setattr(jobs, "monotonic", lambda: tick[0])

    def slow_quote(codes):
        if provider.fetch_realtime_quotes.call_count == expire_call:
            tick[0] += 1200
        return pd.DataFrame([{"etf_code": codes[0], "price": 10}])

    provider.fetch_realtime_quotes.side_effect = slow_quote
    svc.db.rollback()
    with (
        pytest.raises(jobs.PaperBudgetExpired),
        jobs.paper_trade_lease() as lease,
        PaperRunProgress() as report,
    ):
        svc.progress = report
        svc.auto_trade_from_signals(1, DAY, scheduler_lease=lease)
    assert '"state":"budget_exhausted"' in capsys.readouterr().out
    assert provider.fetch_realtime_quotes.call_count == expire_call
    assert not jobs.get_redis_client().exists("lock:paper_trade_auto")
    assert svc.db.query(PaperTradeOrder).count() == 0
    assert svc.get_account(1).cash == 1000


@pytest.mark.parametrize("mode", ["missing", "unavailable", "ok", "expired", "manual"])
def test_cn_full_market_snapshot_only_shared_for_scheduled_sizing(replay, monkeypatch, mode):
    from app.services import paper_trading_service as paper

    svc, sid, provider = replay
    signal = svc.db.get(Signal, sid)
    svc.get_account(1).currency = "CNY"
    codes = ["510300.SH", "510500.SH"]
    for code in codes:
        svc.db.add(ETFInfo(code=code, name="Sim", market="A股", instrument_type="ETF"))
    svc.db.flush()
    signal.etf_code = codes[0]
    svc.db.add(
        Signal(
            strategy_id=signal.strategy_id,
            etf_code=codes[1],
            signal_type="BUY",
            strength=50,
            trade_date=DAY,
        )
    )
    svc.db.commit()
    tick = [0.0]
    monkeypatch.setattr(paper, "monotonic", lambda: tick[0])
    stages = []
    original = svc._read_quotes

    def observe(requested, stage):
        stages.append((requested, stage))
        if stage == "execution":
            tick[0] += 16 if mode == "expired" else 1
        return original(requested, stage)

    def quotes(requested):
        if mode == "unavailable":
            raise ValueError("provider unavailable")
        return pd.DataFrame(
            [
                {"etf_code": c, "price": 11 if stages[-1][1] == "execution" else 10}
                for c in requested
                if mode != "missing" or c == codes[0]
            ]
        )

    monkeypatch.setattr(svc, "_read_quotes", observe)
    provider.fetch_realtime_quotes.side_effect = quotes
    orders = svc.auto_trade_from_signals(
        1, DAY, scheduler_lease=None if mode == "manual" else Mock()
    )
    sizing = [items for items, stage in stages if stage == "sizing"]
    assert sizing == (
        [[c] for c in codes] if mode == "manual" else [codes] * (2 if mode == "expired" else 1)
    )
    count = {"missing": 1, "unavailable": 0}.get(mode, 2)
    assert len(orders) == count
    assert [items for items, stage in stages if stage == "execution"] == [
        [c] for c in codes[:count]
    ]
    if count:
        assert orders[0].quantity == 5
        assert orders[0].price == 11


@pytest.mark.parametrize("stalled", ["sizing", "valuation", "execution"])
def test_stalled_adapter_cannot_fill_late_or_start_another_request(
    replay, monkeypatch, capsys, stalled
):
    from threading import Event, get_ident

    from app.core import paper_trade_lease as jobs
    from app.core.paper_progress import PaperRunProgress

    svc, _, provider = replay
    if stalled == "valuation":
        svc.place_order(1, CODE, "BUY", Decimal("1"))
    svc.db.rollback()
    provider.reset_mock()
    svc._providers["us"] = provider
    owner = get_ident()
    observed = []
    release = Event()
    monkeypatch.setattr(jobs, "_QUOTE_WAIT_SECONDS", 0.25)

    def slow_read(codes):
        observed.append(get_ident())
        if len(observed) == (1 if stalled == "sizing" else 2):
            release.wait(5)
        return pd.DataFrame([{"etf_code": codes[0], "price": 10}])

    provider.fetch_realtime_quotes.side_effect = slow_read
    try:
        with (
            pytest.raises(jobs.PaperQuoteTimeout),
            jobs.paper_trade_lease() as lease,
            PaperRunProgress() as report,
        ):
            svc.progress = report
            svc.quote_lease = lease
            svc.auto_trade_from_signals(1, DAY, scheduler_lease=lease)
        assert '"state":"quote_timeout"' in capsys.readouterr().out
        assert not svc.db.in_transaction()
        assert not jobs.get_redis_client().exists("lock:paper_trade_auto")
        assert observed and owner not in observed
        with jobs.paper_trade_lease() as other, pytest.raises(jobs.PaperQuoteTimeout):
            other.read_quote(lambda: pytest.fail("another provider started"))
    finally:
        release.set()
        assert jobs._quote_slot.acquire(timeout=2)
        jobs._quote_slot.release()
    assert svc.db.query(PaperTradeOrder).count() == int(stalled == "valuation")
    assert svc.get_account(1).cash == (990 if stalled == "valuation" else 1000)
    assert report.quotes[f"{stalled}.us"]["errors"] == 1


def test_scheduled_reader_distinguishes_upstream_timeout_and_recovers(replay):
    from app.core import paper_trade_lease as jobs

    svc, _, provider = replay
    svc._providers["us"] = provider
    svc.db.rollback()
    with jobs.paper_trade_lease() as lease:
        svc.quote_lease = lease
        provider.fetch_realtime_quotes.side_effect = TimeoutError()
        assert not svc.auto_trade_from_signals(1, DAY, scheduler_lease=lease)
        provider.fetch_realtime_quotes.side_effect = None
        assert len(svc.auto_trade_from_signals(1, DAY, scheduler_lease=lease)) == 1
    assert svc.db.query(PaperTradeOrder).count() == 1


def test_schedule_is_explicit_owned_and_requires_a_live_user(replay):
    from app.models.user import User

    svc, _, provider = replay
    account = svc.create_account("manual", user_id=1)
    assert account.scheduled_since is None
    assert not svc.set_schedule(account.id, 2, True)
    aid = account.id
    svc.db.commit()
    assert not svc.auto_trade_from_signals(aid, DAY, scheduler_lease=Mock())
    svc.set_schedule(account.id, 1, True)
    assert account.id in {a.id for a in svc.scheduled_accounts()}
    svc.db.delete(svc.db.get(User, 1))
    svc.db.commit()
    assert account.id not in {a.id for a in svc.scheduled_accounts()}
    aid = account.id
    svc.db.commit()
    assert not svc.auto_trade_from_signals(aid, DAY, scheduler_lease=Mock())
    provider.fetch_realtime_quotes.assert_not_called()


def test_cross_market_fill_denied_before_quotes(replay):
    svc, _, provider = replay
    account = svc.create_account("domestic", user_id=1, currency="CNY")
    with pytest.raises(PaperTradingError, match="跨币种"):
        svc.place_order(account.id, CODE, "BUY", Decimal(1))
    provider.fetch_realtime_quotes.assert_not_called()


@pytest.mark.parametrize("anchor", ["2026-10-05", "2026-12-25", "bad", None])
def test_scheduled_signal_rejects_wrong_or_malformed_declared_anchor(replay, anchor):
    svc, sid, provider = replay
    svc.db.get(Signal, sid).extra_data = {"as_of_date": anchor, "stale": False}
    svc.db.commit()
    assert not svc.auto_trade_from_signals(1, DAY, scheduler_lease=Mock())
    provider.fetch_realtime_quotes.assert_not_called()
    assert svc.db.query(PaperTradeOrder).count() == 0
