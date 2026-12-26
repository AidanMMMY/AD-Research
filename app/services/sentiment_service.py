"""AI sentiment analysis service.

Ingests news articles from Finnhub and GDELT, classifies sentiment
using LLM (or pre-computed scores from GDELT), and stores results.

Finnhub free tier: 60 req/min, company news endpoint.
GDELT: completely free, unlimited, pre-computed "tone" scores.
"""

import json
import logging
from datetime import date, datetime, timedelta
from functools import cached_property
from typing import Any

from sqlalchemy.orm import Session

from app.data.providers.finnhub_provider import FinnhubProvider
from app.models.etf import ETFInfo
from app.models.research import SentimentData
from app.services.llm import LLMService, get_llm_provider
from app.services.news.evidence import trusted_sentiment
from app.services.symbol_mapper import internal_code

logger = logging.getLogger(__name__)


class SentimentFetchError(Exception):
    """Raised when sentiment data cannot be retrieved from an external source.

    Distinct from "no sentiment data exists yet" — this is a hard failure
    (network error, auth issue, upstream provider outage) that the caller
    should surface to the user as 503 rather than silently treat as
    "no data".
    """


class SentimentService:
    """Multi-source sentiment analysis service."""

    def __init__(self, db: Session) -> None:
        self.db = db

    @cached_property
    def llm(self) -> LLMService:
        return LLMService(get_llm_provider())

    @cached_property
    def finnhub(self) -> FinnhubProvider:
        return FinnhubProvider()

    # ------------------------------------------------------------------
    # Finnhub News Ingestion
    # ------------------------------------------------------------------

    def ingest_finnhub_news(
        self, instrument_code: str, lookback_days: int = 3
    ) -> int:
        """Fetch and classify news articles for a single instrument.

        Returns count of new articles ingested.

        Raises ``SentimentFetchError`` when the upstream Finnhub fetch
        fails. This is intentionally distinct from "no articles available"
        (which is a normal, non-error state) so callers can return a 503
        to the user instead of silently masking a provider outage.
        """
        to_date = date.today()
        from_date = to_date - timedelta(days=lookback_days)

        # Normalize to the internal code convention and refuse instruments
        # that are not in etf_info: inserting them would violate the
        # sentiment_data -> etf_info FK at commit time.
        try:
            code = internal_code(instrument_code)[:20]
        except ValueError:
            code = (instrument_code or "")[:20]
        if not self.db.query(ETFInfo.code).filter(ETFInfo.code == code).first():
            logger.warning(
                "Skipping Finnhub news ingest: %r (internal %r) not in etf_info",
                instrument_code,
                code,
            )
            return 0

        try:
            articles = self.finnhub.fetch_company_news(
                instrument_code, from_date, to_date
            )
        except Exception as exc:
            logger.warning(
                "Finnhub news fetch failed for %s: %s", instrument_code, exc
            )
            raise SentimentFetchError(
                f"Failed to fetch news for {instrument_code} from Finnhub: {exc}"
            ) from exc

        count = 0
        # Batch the dedup check into one query (perf audit 2026-08-06) —
        # previously this issued one SELECT per article.
        existing_urls = {
            r[0]
            for r in (
                self.db.query(SentimentData.url)
                .filter(SentimentData.instrument_code == code)
                .filter(SentimentData.source == "finnhub_news")
                .all()
            )
        }
        for article in articles[:20]:  # Limit per run to manage LLM costs
            url = article.get("url", "")
            if url in existing_urls:
                continue

            headline = article.get("headline", "")
            summary = article.get("summary", "")

            # Classify sentiment via LLM
            sentiment = self._classify_sentiment(headline, summary)

            record = SentimentData(
                instrument_code=code,
                source="finnhub_news",
                title=headline,
                content=summary,
                url=article.get("url", ""),
                sentiment_score=sentiment.get("score", 0),
                sentiment_label=sentiment.get("label", "neutral"),
                confidence=sentiment.get("confidence", 0.5),
                published_at=self._parse_datetime(article.get("datetime")),
            )
            self.db.add(record)
            count += 1

        if count:
            self.db.commit()
            logger.info("Ingested %d Finnhub news for %s", count, code)

        return count

    def ingest_finnhub_news_batch(
        self, instrument_codes: list[str], lookback_days: int = 3
    ) -> int:
        """Ingest news for multiple instruments. Rate-limited for free tier."""
        total = 0
        for code in instrument_codes[:10]:  # Limit to 10 instruments per batch
            total += self.ingest_finnhub_news(code, lookback_days)
        return total

    # ------------------------------------------------------------------
    # Sentiment Classification
    # ------------------------------------------------------------------

    def _classify_sentiment(
        self, headline: str, summary: str
    ) -> dict[str, Any]:
        """Classify sentiment of a news article using LLM."""
        prompt = f"""标题: {headline}

摘要: {summary}

请分类这篇新闻对相关股票的情绪影响。只返回JSON：
{{"label": "positive|negative|neutral", "score": -1.0到1.0之间, "confidence": 0.0到1.0之间}}
"""
        try:
            result = self.llm.complete_with_cache(
                prompt=prompt,
                system=self.llm.SENTIMENT_SYSTEM,
                max_tokens=100,
                temperature=0.1,
            )
            return self._parse_json_response(result)
        except Exception as exc:
            logger.warning("Sentiment classification failed: %s", exc)
            return {"label": "neutral", "score": 0.0, "confidence": 0.3}

    # ------------------------------------------------------------------
    # Aggregate Sentiment
    # ------------------------------------------------------------------

    def get_aggregate_sentiment(
        self, instrument_code: str, lookback_days: int = 7
    ) -> dict[str, Any] | None:
        """Compute aggregate sentiment for an instrument."""
        since = datetime.now() - timedelta(days=lookback_days)

        records = (
            self.db.query(SentimentData)
            .filter(trusted_sentiment())
            .filter(SentimentData.instrument_code == instrument_code)
            .filter(SentimentData.ingested_at >= since)
            .all()
        )

        if not records:
            return None

        scores = [float(r.sentiment_score) for r in records if r.sentiment_score is not None]
        if not scores:
            return None

        avg_score = sum(scores) / len(scores)
        positive = sum(1 for s in scores if s > 0.1)
        negative = sum(1 for s in scores if s < -0.1)
        neutral = len(scores) - positive - negative

        if avg_score > 0.15:
            label = "positive"
        elif avg_score < -0.15:
            label = "negative"
        else:
            label = "neutral"

        instrument = (
            self.db.query(ETFInfo)
            .filter(ETFInfo.code == instrument_code)
            .first()
        )

        return {
            "instrument_code": instrument_code,
            "name": instrument.name if instrument else None,
            "name_zh": instrument.name_zh if instrument else None,
            "avg_score": round(avg_score, 4),
            "label": label,
            "positive_count": positive,
            "negative_count": negative,
            "neutral_count": neutral,
            "total_articles": len(scores),
            "period_days": lookback_days,
        }

    def get_market_sentiment(
        self, instrument_codes: list[str], lookback_days: int = 7
    ) -> list[dict[str, Any]]:
        """Get aggregate sentiment for multiple instruments.

        Batched (perf audit 2026-08-07): the previous implementation called
        ``get_aggregate_sentiment`` per code, which issued one
        ``sentiment_data`` SELECT *plus* one ``etf_info`` SELECT per
        instrument (2N queries for N codes). This implementation does it
        in 2 queries total.
        """
        if not instrument_codes:
            return []

        since = datetime.now() - timedelta(days=lookback_days)

        # 1) Batch all sentiment rows for the requested codes in one query.
        sentiment_rows = (
            self.db.query(SentimentData)
            .filter(trusted_sentiment())
            .filter(
                SentimentData.instrument_code.in_(instrument_codes),
                SentimentData.ingested_at >= since,
            )
            .all()
        )
        by_code: dict[str, list[SentimentData]] = {}
        for r in sentiment_rows:
            by_code.setdefault(r.instrument_code, []).append(r)

        # 2) Batch all instrument info in one query.
        instruments = {
            i.code: i
            for i in (
                self.db.query(ETFInfo)
                .filter(ETFInfo.code.in_(instrument_codes))
                .all()
            )
        }

        results: list[dict[str, Any]] = []
        for code in instrument_codes:
            records = by_code.get(code, [])
            scores = [
                float(r.sentiment_score)
                for r in records
                if r.sentiment_score is not None
            ]
            if not scores:
                continue

            avg_score = sum(scores) / len(scores)
            positive = sum(1 for s in scores if s > 0.1)
            negative = sum(1 for s in scores if s < -0.1)
            neutral = len(scores) - positive - negative

            if avg_score > 0.15:
                label = "positive"
            elif avg_score < -0.15:
                label = "negative"
            else:
                label = "neutral"

            instrument = instruments.get(code)
            results.append({
                "instrument_code": code,
                "name": instrument.name if instrument else None,
                "name_zh": instrument.name_zh if instrument else None,
                "avg_score": round(avg_score, 4),
                "label": label,
                "positive_count": positive,
                "negative_count": negative,
                "neutral_count": neutral,
                "total_articles": len(scores),
                "period_days": lookback_days,
            })
        return results

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _parse_json_response(self, text: str) -> dict[str, Any]:
        text = text.strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
        if "{" in text:
            try:
                return json.loads(text[text.index("{"): text.rindex("}") + 1])
            except json.JSONDecodeError:
                pass
        return {}

    @staticmethod
    def _parse_datetime(value: Any) -> datetime | None:
        if not value:
            return None
        try:
            if isinstance(value, int | float):
                return datetime.fromtimestamp(value)
            return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (ValueError, TypeError):
            return None
