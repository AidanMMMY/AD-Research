from datetime import date
from unittest.mock import patch

import pandas as pd
import pytest

from app.data.pipelines.us_backfill import USHistoricalBackfillPipeline
from app.data.providers.yfinance_provider import YFinanceProvider
from app.models.etf import ETFInfo, InstrumentDailyBar

DAY = date(2026, 6, 1)


def prices(*tickers: str) -> pd.DataFrame:
    fields = {"Open": 10, "High": 12, "Low": 9, "Close": 11, "Volume": 100, "Adj Close": 5.5}
    frame = pd.DataFrame(
        {(field, ticker): [value] * 3 for field, value in fields.items() for ticker in tickers},
        index=pd.date_range(DAY, periods=3),
        dtype=float,
    )
    frame.columns.names = ("Price", "Ticker")
    return frame


@pytest.fixture
def feed(monkeypatch):
    data = prices("ALFA", "BETA")
    monkeypatch.setattr("app.data.providers.yfinance_provider.yf.download", lambda **kwargs: data)
    monkeypatch.setattr("app.data.providers.yfinance_provider.time.sleep", lambda _: None)
    return data


@pytest.mark.parametrize(
    ("field", "invalid"),
    [
        ("Close", float("nan")),
        ("Volume", float("nan")),
        ("Low", 0),
        ("Open", float("inf")),
        ("High", 8),
    ],
)
def test_joined_calendar_gap_only_skips_one_bar(feed, field, invalid):
    feed.loc[feed.index[1], (field, "ALFA")] = invalid
    bars = YFinanceProvider().fetch_daily_bars(["ALFA.US", "BETA.US"], DAY, date(2026, 6, 4))
    assert bars.attrs["rejected_bars"] == 1
    assert len(bars) == 5
    assert bars[bars.etf_code == "ALFA.US"].trade_date.tolist() == [DAY, date(2026, 6, 3)]
    assert bars[bars.etf_code == "BETA.US"].shape[0] == 3


def test_single_symbol_multiindex_and_zero_volume(feed):
    feed.loc[feed.index[0], ("Volume", "ALFA")] = 0
    bars = YFinanceProvider().fetch_daily_bars(["ALFA.US"], DAY, date(2026, 6, 4))
    assert bars.volume.tolist() == [0, 100, 100]
    assert set(bars.etf_code) == {"ALFA.US"}


def test_backfill_partial_preserves_existing_fields_and_works_after_gap(
    db_session, feed, monkeypatch
):
    feed.loc[feed.index[1], ("Close", "ALFA")] = float("nan")
    db_session.add_all(
        [ETFInfo(code=code, name=code, market="US") for code in ("ALFA.US", "BETA.US")]
    )
    db_session.flush()
    db_session.add(
        InstrumentDailyBar(etf_code="ALFA.US", trade_date=DAY, pre_close=10, turnover_rate=3)
    )
    db_session.commit()
    pipe = USHistoricalBackfillPipeline(db_session)
    monkeypatch.setattr(pipe, "_select_batch", lambda *args: ["ALFA.US", "BETA.US"])
    monkeypatch.setattr(pipe.provider, "fetch_daily_bars", lambda *args: pd.DataFrame())
    monkeypatch.setattr(
        "app.data.pipelines.us_backfill.cache_invalidate_pattern", lambda *args: None
    )
    with patch.object(pipe, "_record_fetch_results") as record:
        result = pipe.run()
    record.assert_called_once_with(["ALFA.US", "BETA.US"], {"ALFA.US", "BETA.US"})
    assert result.success and result.records == 5, result.error
    assert pipe._log.status == "partial"
    assert pipe._log.extra_data["rejected_bars"] == 1
    first = db_session.get(InstrumentDailyBar, ("ALFA.US", DAY))
    assert first.pre_close == 10 and first.turnover_rate == 3
    assert first.close == 11 and first.adj_factor == 0.5
    assert db_session.get(InstrumentDailyBar, ("ALFA.US", date(2026, 6, 2))) is None
    assert db_session.get(InstrumentDailyBar, ("ALFA.US", date(2026, 6, 3))).close == 11


def test_invalid_primary_prices_cannot_suppress_fallback(feed, db_session, monkeypatch):
    job = USHistoricalBackfillPipeline(db_session)
    monkeypatch.setattr(job, "_select_batch", lambda *args: ["ALFA.US"])
    invalid = pd.DataFrame(
        [
            {
                "etf_code": "ALFA.US",
                "open": 10,
                "high": 12,
                "low": 9,
                "close": 0,
                "volume": 100,
                "trade_date": DAY,
            }
        ]
    )
    monkeypatch.setattr(job.provider, "fetch_daily_bars", lambda *args: invalid)
    with patch.object(job, "_record_fetch_results"):
        bars = job.extract()
    assert bars["close"].tolist() == [11, 11, 11]
    assert bars.attrs["rejected_bars"] == 1


def test_individual_download_keeps_dates_after_missing_volume(feed, monkeypatch):
    data = prices("BETA").xs("BETA", level="Ticker", axis=1)
    data.loc[data.index[1], "Volume"] = float("nan")
    monkeypatch.setattr(
        "app.data.providers.yfinance_provider.yf.download", lambda **kw: pd.DataFrame()
    )
    with patch("app.data.providers.yfinance_provider.yf.Ticker") as ticker:
        ticker.return_value.history.return_value = data
        bars = YFinanceProvider().fetch_daily_bars(["BETA.US"], DAY, date(2026, 6, 4))
    assert bars.trade_date.tolist() == [DAY, date(2026, 6, 3)]
    assert bars.adj_factor.tolist() == [0.5, 0.5]
    assert bars.attrs["rejected_bars"] == 1
