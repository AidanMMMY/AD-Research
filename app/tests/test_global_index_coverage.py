"""Offline normalized-source coverage. No scheduler, network or database."""

from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest

from app.core.etl_log_helper import _resolve_status
from app.services.macro import global_indices_fetcher as job

START = datetime(2026, 12, 30, 9, tzinfo=UTC)
CODES = ["global_csi300", "global_shcomp", "global_szse"]


def rows(day):
    return (
        [{"code": code, "period": day, "value": 10.0} for code in CODES],
        [{"code": code, "trade_date": day, "close": 10.0} for code in CODES],
    )


def coverage(cards, bars, started=START):
    return job._cn_input_coverage(
        started,
        cards,
        bars,
        {"akshare": {"written": len(cards)}, "akshare_ohlcv": {"written": len(bars)}},
    )


def test_no_interchange_between_cards_bars_codes_and_days():
    cards, bars = rows("2026-12-30")
    cards[0]["period"] = "2026-12-29"
    bars[-1]["trade_date"] = "2026-12-31"
    result = coverage(cards, bars)
    assert result["akshare"]["missing"] == [CODES[0]]
    assert result["akshare_ohlcv"]["missing"] == [CODES[-1]]
    assert result["reason"] == "cn_index_coverage_incomplete"


@pytest.mark.parametrize("price", [0, None, float("nan"), -1])
def test_invalid_price_cannot_establish_freshness(price):
    cards, bars = rows("2026-12-30")
    bars[1]["close"] = price
    assert coverage(cards, bars)["akshare_ohlcv"]["missing"] == [CODES[1]]


def test_pre_close_and_holiday_clip():
    cards, bars = rows("2026-12-29")
    assert "reason" not in coverage(cards, bars, START.replace(hour=6))
    cards, bars = rows("2026-12-31")
    assert "reason" not in coverage(cards, bars, datetime(2027, 1, 1, 9, tzinfo=UTC))


def test_calendar_gap_and_write_mismatch():
    cards, bars = rows("2026-12-30")
    assert coverage(cards, bars, datetime(2028, 1, 6, 9, tzinfo=UTC)) == {
        "reason": "calendar_unavailable"
    }
    result = job._cn_input_coverage(
        START, cards, bars, {"akshare": {"written": 2}, "akshare_ohlcv": {"written": 3}}
    )
    assert result["reason"] == "cn_index_coverage_incomplete"
    assert (
        result["akshare"]["missing"] == []
        and not result["akshare"]["write_count_matches"]
    )


@pytest.mark.parametrize(
    "through,expected", [("2026-12-29", "partial"), ("2026-12-30", "success")]
)
def test_real_orchestrator_with_rolling_rows(monkeypatch, through, expected):
    from app.core.calendar import last_n_trading_days

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return START.astimezone(tz)

    dates = last_n_trading_days(40, datetime.fromisoformat(through).date())
    cards = [r for day in dates[-30:] for r in rows(day.isoformat())[0]]
    bars = [r for day in dates for r in rows(day.isoformat())[1]]
    session = MagicMock()
    service = MagicMock()
    service.upsert_observations.return_value = len(cards)
    bar_service = MagicMock()
    bar_service.upsert_bars.side_effect = len
    monkeypatch.setattr(job, "datetime", Clock)
    monkeypatch.setattr(job, "SessionLocal", lambda: session)
    monkeypatch.setattr(job, "MacroDataService", lambda _db: service)
    monkeypatch.setattr(job, "fetch_a_share_indices", lambda: cards)
    monkeypatch.setattr(job, "fetch_international_indices", lambda: [])
    monkeypatch.setattr(job, "fetch_macro_fx_rates_commodities", lambda: {})
    monkeypatch.setattr(job, "fetch_a_share_ohlcv", lambda **_kwargs: bars)
    monkeypatch.setattr(
        "app.data.providers.yfinance_indices_provider.fetch_yfinance_ohlcv_bars",
        lambda **_kwargs: [],
    )
    monkeypatch.setattr(
        "app.services.macro.global_index_bar_service.GlobalIndexBarService",
        lambda _db: bar_service,
    )
    result = job.run_global_indices_refresh.__wrapped__()
    assert result["written"] == 210
    assert _resolve_status(result) == expected
    service.upsert_observations.assert_called_once()
    assert bar_service.upsert_bars.call_count == 2
    assert (
        result["per_source"]["akshare"]["cn_input_coverage"]["expected"] == "2026-12-30"
    )
