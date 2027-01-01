"""Event data service.

A single source-of-truth layer that aggregates *events* (currently news
sentiment) for a given instrument over a lookback window. Strategies query
this service instead of hitting the raw tables directly.

Sentiment sources, in priority order:

1. ``sentiment_data`` (LLM pipeline output, ``instrument_code`` keyed,
   score range ``-1.0 .. 1.0``). This is the richest signal when present.
2. ``news_article`` joined to ``news_article_symbol`` (``symbol`` keyed).
   Uses only a bound numeric article score when no per-symbol score for
   the same publication is available. A headline alone cannot drive a trade.

All per-article scores are normalised to ``0.0 .. 1.0`` (0 = maximally
bearish, 0.5 = neutral, 1 = maximally bullish) before aggregation so the
strategy layer sees one consistent scale.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from sqlalchemy.orm import Session

from app.models.research import SentimentData
from app.services.news._model_loader import NewsArticle, NewsArticleSymbol
from app.services.news.evidence import rated, trusted_link, trusted_sentiment
from app.services.symbol_mapper import internal_code

# Neutral band around 0.5 used to bucket a normalised score.
_NEUTRAL_LOW = 0.45
_NEUTRAL_HIGH = 0.55


def _bucket(score: float) -> str:
    """Classify a normalised (0..1) score into pos / neg / neutral."""
    if score > _NEUTRAL_HIGH:
        return "positive"
    if score < _NEUTRAL_LOW:
        return "negative"
    return "neutral"


class EventDataService:
    """Aggregates event signals for strategies over a lookback window."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_news_sentiment(
        self,
        code: str,
        trade_date: date,
        lookback_days: int = 5,
    ) -> dict:
        """Aggregate news sentiment for ``code`` over the lookback window.

        Args:
            code: Instrument symbol, internal (``AAPL.US``) or plain
                (``AAPL``); it is normalised via
                :func:`app.services.symbol_mapper.internal_code`.
            trade_date: The as-of date; the window is
                ``[trade_date - lookback_days, trade_date]`` inclusive.
            lookback_days: Number of calendar days to look back.

        Returns:
            ``{"avg_sentiment": float 0..1, "count": int,
               "positive": int, "negative": int, "neutral": int}``.
            ``avg_sentiment`` defaults to ``0.5`` (neutral) when no
            events are found.
        """
        symbol = internal_code(code)
        start = datetime.combine(trade_date - timedelta(days=lookback_days), time.min)
        end = datetime.combine(trade_date, time.max)

        scores: list[float] = []
        publications: set[tuple[str, date]] = set()

        # --- Source 1: sentiment_data (LLM pipeline, -1..1) --------------
        rows = (
            self.db.query(SentimentData)
            .filter(trusted_sentiment())
            .filter(SentimentData.instrument_code == symbol)
            .filter(SentimentData.sentiment_score.isnot(None))
            .filter(SentimentData.published_at >= start)
            .filter(SentimentData.published_at <= end)
            .order_by(SentimentData.ingested_at.desc(), SentimentData.id.desc())
            .all()
        )
        for row in rows:
            try:
                raw = float(row.sentiment_score)
            except (TypeError, ValueError):
                continue
            if row.url:
                key = (row.url, row.published_at.date())
                if key in publications:
                    continue
                publications.add(key)
            # -1..1 -> 0..1
            scores.append(max(0.0, min(1.0, (raw + 1.0) / 2.0)))

        # --- Source 2: news_article via news_article_symbol -------------
        articles = (
            self.db.query(NewsArticle)
            .join(NewsArticleSymbol, NewsArticleSymbol.article_id == NewsArticle.id)
            .filter(trusted_link(), rated(NewsArticle), NewsArticleSymbol.symbol == symbol)
            .filter(NewsArticle.published_at >= start)
            .filter(NewsArticle.published_at <= end)
            .filter(NewsArticle.sentiment_score.isnot(None))
            .order_by(NewsArticle.sentiment_processed_at.desc(), NewsArticle.id.desc())
            .all()
        )
        for art in articles:
            if art.url:
                key = (art.url, art.published_at.date())
                if key in publications:
                    continue
                publications.add(key)
            # -100..100 -> 0..1
            scores.append(max(0.0, min(1.0, (float(art.sentiment_score) + 100.0) / 200.0)))

        count = len(scores)
        if count == 0:
            return {
                "avg_sentiment": 0.5,
                "count": 0,
                "positive": 0,
                "negative": 0,
                "neutral": 0,
            }

        avg = sum(scores) / count
        buckets = {"positive": 0, "negative": 0, "neutral": 0}
        for s in scores:
            buckets[_bucket(s)] += 1

        return {
            "avg_sentiment": avg,
            "count": count,
            "positive": buckets["positive"],
            "negative": buckets["negative"],
            "neutral": buckets["neutral"],
        }
