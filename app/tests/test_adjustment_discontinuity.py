from datetime import date
from types import SimpleNamespace as Bar

import pytest

from app.data.adjustment_quality import (
    AdjustmentDiscontinuity,
    check_bars,
    check_indicator_history,
    suspect,
)
from app.data.repositories.price_repository import _bars_to_dataframe


@pytest.mark.parametrize(
    ("day", "end", "close", "last", "a", "b", "real"),
    [
        ("2022-10-24", "2022-10-25", 1501.28, 1479.75, 7.5546, 0.87373790, 7.5544),
        ("2024-12-31", "2025-01-02", 1524.0, 1488.0, 0.94206771, 8.1454, 8.1459),
    ],
)
def test_raw_stays_readable_until_dated_evidence_restores_adjustment(
    day, end, close, last, a, b, real
):
    bars = [
        Bar(
            etf_code="600519.SH",
            trade_date=date.fromisoformat(d),
            pre_close=close,
            open=c,
            high=c,
            low=c,
            close=c,
            volume=10,
            amount=10,
            adj_factor=f,
            change_pct=0,
            turnover_rate=None,
        )
        for d, c, f in [(day, close, a), (end, last, b)]
    ]
    with pytest.raises(AdjustmentDiscontinuity) as err:
        _bars_to_dataframe(bars, True)
    assert err.value.detail["end"] == end
    assert list(_bars_to_dataframe(bars, False).close) == [close, last]
    for bar in bars:
        bar.adj_factor = real
    data = _bars_to_dataframe(bars, True)
    assert data.adj_close.iloc[1] / data.adj_close.iloc[0] == pytest.approx(last / close)


def test_reference_dividend_split_cross_market_and_multi_code():
    a, b = date(2024, 12, 31), date(2025, 1, 2)
    assert not suspect("X.SH", a, b, 100, 98, 5, 500 / 98, 98)
    assert not suspect("X.US", a, b, 100, 10, 1, 10)
    assert not suspect("X.SH", a, b, 100, 50, 1, 2, 50)
    assert suspect("X.SH", a, b, 100, 101, 1, 1.04, 100)
    assert not suspect("X.US", a, b, 100, 101, 1, 1.04, 100)
    assert suspect("X.US", a, b, 100, 101, 1, 10)
    assert not suspect("X.SH", a, b, 100, 101, 8.1459, 8.1454, 100)
    check_bars([Bar(etf_code="X.SH"), Bar(etf_code="Y.SH")])
    with pytest.raises(AdjustmentDiscontinuity) as err:
        check_indicator_history(None, "600519.SH", a, b)
    assert err.value.detail["code"] == "indicator_history_quarantined"


def test_double_split_and_real_split_are_distinct():
    a, b = date(2025, 8, 1), date(2025, 8, 4)
    assert suspect("512000.SH", a, b, 1.138, 0.572, 1.98951049, 1)
    assert not suspect("512000.SH", a, b, 1.138, 0.572, 1, 2)
    assert suspect("X.US", a, b, 10, 30, 1, 3)
    assert not suspect("X.US", a, b, 10, 30, 3, 1)
    assert not suspect("X.US", a, b, 10, 30, 1, 1)


def test_legacy_etf_writer_cannot_open_a_session(monkeypatch):
    from scripts import fix_etf_adj_factor as legacy

    monkeypatch.setattr("sys.argv", ["fix_etf_adj_factor.py"])
    monkeypatch.setattr(legacy, "SessionLocal", lambda: pytest.fail("unexpected database access"))
    with pytest.raises(SystemExit) as exc:
        legacy.main()
    assert exc.value.code == 2


def test_persisted_indicator_warmup_and_pre_event_view(db_session):
    from datetime import timedelta

    from app.models.etf import ETFInfo, InstrumentDailyBar

    code = "EXAMPLE.US"
    day = date(2025, 1, 3)
    db_session.add(ETFInfo(code=code, market="US", name="Example", instrument_type="ETF"))
    db_session.flush()
    for i in range(301):
        db_session.add(
            InstrumentDailyBar(
                etf_code=code,
                trade_date=day + timedelta(days=i),
                close=200 if i == 0 else 100,
                adj_factor=2 if i == 0 else 1,
            )
        )
    db_session.flush()
    check_indicator_history(db_session, code, day, day)
    endpoint = day + timedelta(days=299)
    with pytest.raises(AdjustmentDiscontinuity) as err:
        check_indicator_history(db_session, code, endpoint, endpoint)
    assert err.value.detail["code"] == "indicator_history_quarantined"
    check_indicator_history(
        db_session, code, endpoint + timedelta(days=1), endpoint + timedelta(days=1)
    )


@pytest.mark.parametrize(
    "day",
    ["2022-10-24", "2026-03-31", "2026-11-09", "2026-11-23", "2026-11-30", "2026-12-28"],
)
def test_replay_mismatch_cannot_escape_through_batch_or_single(day):
    from app.data.adjustment_quality import check_latest_batch

    d = date.fromisoformat(day)
    with pytest.raises(AdjustmentDiscontinuity):
        check_indicator_history(None, "600519.SH", d, d)
    with pytest.raises(AdjustmentDiscontinuity):
        check_latest_batch(None, [Bar(etf_code="600519.SH", trade_date=d)])


def test_unaffected_windows_still_readable(db_session):
    from app.data.adjustment_quality import check_latest_batch

    for day in ["2022-10-21", "2026-04-01", "2026-11-24", "2026-12-29", "2026-12-30"]:
        d = date.fromisoformat(day)
        check_indicator_history(db_session, "600519.SH", d, d)
        check_latest_batch(db_session, [Bar(etf_code="600519.SH", trade_date=d)])
    check_indicator_history(db_session, "600518.SH", date(2026, 11, 30), date(2026, 12, 28))


@pytest.mark.parametrize(
    "symbol,day,hidden",
    [
        ("600519.SH", "2026-04-01", True),
        ("600519.SH", "2026-11-06", True),
        ("600519.SH", "2026-11-24", True),
        ("600519.SH", "2026-12-29", False),
        ("600518.SH", "2026-11-24", False),
    ],
)
def test_only_affected_atr_is_withheld(symbol, day, hidden):
    from app.models.etf import ETFIndicator
    from app.services.indicator_service import IndicatorService

    row = ETFIndicator(
        etf_code=symbol, trade_date=date.fromisoformat(day), atr14=34.3381, return_1y=0.08, rsi14=40
    )
    out = IndicatorService._to_response(row)
    assert (out.atr14 is None) is hidden and bool(out.atr14_note) is hidden
    assert (row.atr14, out.return_1y, out.rsi14) == (34.3381, 0.08, 40)


@pytest.mark.parametrize("code", ["600026.SH", "000001.SZ"])
def test_old_returns_stay_quarantined_after_price_repair(db_session, code):
    from app.data.adjustment_quality import check_latest_batch

    for d in (date(2022, 10, 24), date(2025, 1, 2), date(2026, 4, 1)):
        with pytest.raises(AdjustmentDiscontinuity) as exc:
            check_indicator_history(db_session, code, d, d)
        assert exc.value.detail["code"] == "indicator_history_quarantined"
        with pytest.raises(AdjustmentDiscontinuity):
            check_latest_batch(db_session, [Bar(etf_code=code, trade_date=d)])
    for d in (date(2022, 10, 21), date(2026, 4, 2), date(2026, 12, 31)):
        check_indicator_history(db_session, code, d, d)
        check_latest_batch(db_session, [Bar(etf_code=code, trade_date=d)])
