"""Point-in-time sentiment windows for the digest and market aggregate."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.api.v1 import research
from app.models.etf import ETFInfo
from app.models.research import SentimentData
from app.services.digest.collector import DigestDataCollector
from app.services.digest.context import DigestContext
from app.services.news._model_loader import NewsArticle
from app.services.sentiment_service import SentimentService
from app.tests.news.evidence_sample import checked_story

END = datetime(2026, 12, 27, 6, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
UTC_END = END.astimezone(UTC).replace(tzinfo=None)
CODE = "600009.SH"


def seed(db_session):
    db_session.add(ETFInfo(code=CODE, name="Example"))
    db_session.flush()
    for age, delay, score in [
        (72, 0, 0.6),
        (1, 0, 0),
        (73, 0, -1),
        (0, 0, -1),
        (-1, 0, -1),
        (8, 8, -1),
        (12, 13, -1),
        (5, 0, None),
        (3, 0, 2),
    ]:
        published = UTC_END - timedelta(hours=age)
        url = f"https://example.org/{age}"
        db_session.add(checked_story(NewsArticle(
            source="wire", source_id=str(age), url_hash=str(age), url=url,
            title=f"Sentiment sample {age}", published_at=published,
            sentiment_processed_at=published + timedelta(hours=delay),
        )))
        db_session.add(
            SentimentData(url=url,
                source="llm_pipeline",
                instrument_code=CODE,
                published_at=published,
                ingested_at=published + timedelta(hours=delay),
                sentiment_score=score,
                sentiment_label="neutral" if score == 0 else "positive",
            )
        )
    db_session.flush()


def test_digest_uses_frozen_publication_and_ingestion_clock(db_session):
    seed(db_session)
    service = SentimentService(db_session)
    with pytest.raises(ValueError, match="timezone-aware"):
        service.get_market_sentiment([CODE], as_of=UTC_END)
    row = service.get_aggregate_sentiment(CODE, 3, as_of=END)
    assert row["total_articles"] == 2 and row["avg_score"] == 0.3
    assert row["neutral_count"] == 1
    ctx = DigestContext(END.date(), END - timedelta(days=1), END)
    ctx.watchlist = {"codes": [CODE, "NONE"]}
    DigestDataCollector(db_session)._collect_sentiment(ctx)
    assert ctx.sentiment == [row]
    assert "2 个标的中 1 个有评分" in ctx.facts["sentiment"]
    ctx.watchlist = {"codes": ["NONE"]}
    DigestDataCollector(db_session)._collect_sentiment(ctx)
    assert ctx.sentiment == [] and "0 个有评分" in ctx.facts["sentiment"]


def test_market_endpoint_distinguishes_missing_day_and_neutral(db_session, monkeypatch):
    seed(db_session)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return END.astimezone(tz)

    monkeypatch.setattr(research, "datetime", Clock)
    result = research.sentiment_data_aggregate(
        db=db_session, days=3, market=None, limit=50, min_articles=1
    )
    for market in ("cn_a", "a_share", "us"):
        filtered = research.sentiment_data_aggregate(
            db=db_session, days=3, market=market, limit=50, min_articles=1
        )
        assert filtered.items == ([] if market == "us" else result.items)
    (item,) = result.items
    assert item.count == 2 and item.avg_score == 0.3
    assert len(item.sparkline) == 14
    assert item.daily_scores == [
        ("2026-12-24", 0.6, 1),
        ("2026-12-25", None, 0),
        ("2026-12-26", None, 0),
        ("2026-12-27", 0.0, 1),
    ]


def test_finnhub_timestamps_are_naive_utc():
    for stamp in [END.timestamp(), END.isoformat(), "2026-12-26T22:30:00Z"]:
        assert SentimentService._parse_datetime(stamp) == UTC_END
    for invalid in [True, None, "bad", 10**40]:
        assert SentimentService._parse_datetime(invalid) is None
