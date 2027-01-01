from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from app.data.pipelines.etf_close import ETFClosingRepair, close_rows
from app.models.etf import ETFInfo, InstrumentDailyBar
from app.services.news.sentiment.sentiment_pipeline import SentimentPipeline

DAY = date(2026, 12, 24)
PREV = date(2026, 12, 23)
CODE = "510300.SH"
ROW = {
    "ts_code": CODE,
    "trade_date": "20261224",
    "open": 4.006,
    "high": 4.015,
    "low": 3.992,
    "close": 4.006,
    "vol": 20809345.84,
    "amount": 8334672.51,
    "pre_close": 4.003,
    "pct_chg": 0.0749,
}


def sample(rows):
    return close_rows(
        pd.DataFrame(rows),
        pd.DataFrame([{"ts_code": CODE, "trade_date": "20261224", "adj_factor": 1.28}]),
        pd.DataFrame([{"ts_code": CODE, "trade_date": "20261223", "adj_factor": 1.25}]),
        DAY,
        PREV,
        {CODE},
        {CODE: 1.0},
    )


def test_close_units_target_date_and_factor_continuity():
    frame = sample([ROW, dict(ROW, ts_code="159001.SZ"), dict(ROW, trade_date="20261223")])
    assert len(frame) == 1
    assert frame.volume.iloc[0] == 2080934584 and frame.amount.iloc[0] == pytest.approx(8334672510)
    assert frame.adj_factor.iloc[0] == pytest.approx(1.024)
    assert sample([dict(ROW, close=8)]).empty
    with pytest.raises(ValueError):
        sample([ROW, ROW])


def test_close_keeps_existing_row(db_session, monkeypatch):
    db_session.add(
        ETFInfo(code=CODE, name="Test", market="A股", instrument_type="ETF", status="active")
    )
    db_session.commit()
    monkeypatch.setattr("app.data.pipelines.etf_close.cache_invalidate_pattern", lambda *_: None)
    pipeline = ETFClosingRepair.__new__(ETFClosingRepair)
    pipeline.db = db_session
    frame = sample([ROW])
    assert pipeline.load(frame) == 1
    frame["close"] = 4.01
    assert pipeline.load(frame) == 0
    assert (
        float(
            db_session.query(InstrumentDailyBar)
            .filter_by(etf_code=CODE, trade_date=DAY)
            .one()
            .close
        )
        == 4.006
    )


async def test_provider_cooldown_does_not_poison_article_cache():
    pipeline = SentimentPipeline.__new__(SentimentPipeline)
    pipeline.llm = SimpleNamespace(provider=SimpleNamespace(is_available=False))
    pipeline.cache = Mock()
    pipeline.cache.get_article.return_value = None
    pipeline.cache.is_article_failed.return_value = False
    result = await pipeline.process_article(
        {"url": "https://example.invalid/story", "title": "test", "body":"Detailed article for testing provider availability."}
    )
    assert result.error == "LLM provider unavailable"
    assert len(pipeline.cache.mock_calls) == 2
