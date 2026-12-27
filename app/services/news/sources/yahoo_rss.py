"""Yahoo Finance RSS crawler.

Public RSS endpoint, no API key required. Returns headlines for one or
more tickers, suitable for daily news / sentiment analysis.

Endpoint
--------
``https://feeds.finance.yahoo.com/rss/2.0/headline?s={ticker}&region=US&lang=en-US``

Rate limit
----------
Space requests two seconds apart. A host refusal ends this batch.
Scheduled polls share a Redis cooldown and respect longer Retry-After
values. Only the rejected ticker may use the existing Finnhub fallback.

Symbols
-------
``fetch()`` accepts either a single ticker (``"AAPL"``) or a list
(``["AAPL", "TSLA"]``). The crawler's main job is per-ticker headlines;
it returns a list of :class:`RawArticle`. Each article's ``extra``
dict contains the originating ticker so downstream storage can write
the ``news_article_symbol`` link.
"""

from __future__ import annotations

import asyncio
import logging
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx

from app.config import get_settings
from app.services.news.crawler.rate_limiter import AsyncTokenBucket
from app.services.news.crawler.symbol_extractor import extract_symbols
from app.services.news.crawler.types import RawArticle
from app.services.news.rss_backoff import cooldown

logger = logging.getLogger(__name__)

YAHOO_RSS_URL = "https://feeds.finance.yahoo.com/rss/2.0/headline"

# Only these HTTP failures may use the configured company-news fallback.
_FALLBACK_STATUS_CODES = frozenset({429, 403})

# How far back to ask Finnhub for when we fall back. Finnhub's free
# company-news endpoint returns at most one week of headlines per call.
_FALLBACK_LOOKBACK_DAYS = 7

# Article ``source`` value used for items produced by the Finnhub
# fallback. We intentionally tag these rows with the same value as
# the primary Yahoo path (``"yahoo_finance"``) so the news-health
# aggregator (which counts per ``source``) can sum both streams
# together. The fallback provenance is preserved in
# ``extra["fallback_from"]`` so consumers that care about the
# distinction can still tell primary vs fallback apart.
_FALLBACK_SOURCE_NAME = "yahoo_finance"


def _to_internal(ticker: str) -> str:
    return f"{ticker.upper().strip()}.US"


@dataclass
class YahooPoll:
    """Public aggregate fields only. No tickers, URLs, payload or credentials."""

    attempted: int = 0
    errors: int = 0
    deferred: int = 0
    cooldown_seconds: int = 0
    http_status: int = 0
    fallback_missing: int = 0
    fallback_attempted: int = 0
    fallback_errors: int = 0
    fallback_articles: int = 0
    state_error: int = 0
    rejected_items: int = 0


_HOST_KEY = "news:discovery:v1:host:feeds.finance.yahoo.com"


class YahooFinanceCrawler:
    """Crawl Yahoo Finance per-ticker headline RSS feeds.

    On HTTP 429 / 403 (Yahoo rejecting non-browser traffic) this
    crawler transparently falls back to Finnhub's
    ``/company-news`` endpoint, provided ``FINNHUB_API_KEY`` is set
    in the environment / settings. If no key is configured the
    fallback is skipped. The poll still records the primary failure.
    """

    source_name = "yahoo_finance"
    rate_limit_per_min = 30
    timeout_seconds = 15.0

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        rate_limiter: AsyncTokenBucket | None = None,
        finnhub_provider: Any | None = None,
        state: Any | None = None,
    ) -> None:
        self._client = client
        self._owns_client = client is None
        self._limiter = rate_limiter or AsyncTokenBucket(1, period_seconds=60 / self.rate_limit_per_min)
        self._state = state
        self._resume_at = 0.0
        self.poll = YahooPoll()
        # Allow tests / callers to inject a mock provider. Lazy-built
        # from settings on first fallback attempt.
        self._finnhub_provider_override = finnhub_provider

    async def __aenter__(self) -> YahooFinanceCrawler:
        if self._client is None:
            self._client = await self._build_client()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _build_client(self) -> httpx.AsyncClient:
        headers = {
            "User-Agent": "AlloyResearch/1.0 (RSS reader)",
            "Accept": "application/rss+xml, application/xml;q=0.9, */*;q=0.8",
        }
        return httpx.AsyncClient(
            headers=headers,
            timeout=self.timeout_seconds,
            follow_redirects=True,
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def fetch(self, tickers: str | Iterable[str]) -> list[RawArticle]:
        """Fetch headlines for one or more tickers.

        Returns a list of :class:`RawArticle`. The ``extra`` dict on
        each article carries ``{"ticker": "AAPL"}`` for traceability.
        On a 429 / 403 the per-ticker fetch transparently falls back
        to Finnhub's company-news endpoint.
        """
        ticker_list = list(dict.fromkeys([tickers] if isinstance(tickers, str) else tickers))
        ticker_list = [t for t in ticker_list if t]
        self.poll = YahooPoll(deferred=len(ticker_list))
        if not ticker_list or self._blocked():
            return []

        articles: list[RawArticle] = []
        async with self:
            for ticker in ticker_list:
                self.poll.attempted += 1
                self.poll.deferred -= 1
                try:
                    rejected = self.poll.rejected_items
                    batch = await self._fetch_one(ticker)
                except httpx.HTTPStatusError as exc:
                    self.poll.errors += 1
                    status = exc.response.status_code
                    self.poll.http_status = status
                    blocked = status in (401, 403, 429, 451, 503) or "retry-after" in exc.response.headers
                    if blocked:
                        self._defer(cooldown(exc.response))
                    if status in _FALLBACK_STATUS_CODES:
                        articles.extend(await self._fetch_finnhub_fallback(ticker, status=status))
                    if blocked:
                        break
                except httpx.RequestError:
                    self.poll.errors += 1
                    self._defer(900)
                    articles.extend(await self._fetch_finnhub_fallback(ticker, status=None))
                    break
                except (ET.ParseError, ValueError, OverflowError) as exc:
                    self.poll.errors += 1
                    logger.warning("Yahoo RSS invalid response (%s)", type(exc).__name__)
                else:
                    if self.poll.rejected_items > rejected:
                        self.poll.errors += 1
                    articles.extend(batch)
        return articles

    def _blocked(self) -> bool:
        # The scheduler passes shared state. Standalone clients also remember
        # refusals when a caller reuses the crawler.
        remaining = self._resume_at - time.monotonic()
        if remaining > 0:
            self.poll.cooldown_seconds = int(remaining) + 1
            return True
        if self._state is None:
            return False
        try:
            ttl = self._state.ttl(_HOST_KEY)
            if ttl >= 0:
                prior = self._state.get(_HOST_KEY)
                if prior in ("401", "403", "429", "451", "503"):
                    self.poll.http_status = int(prior)
        except Exception:
            self.poll.state_error = 1
            return True
        if ttl == -2:
            return False
        if ttl < 0:
            self.poll.state_error = 1
        else:
            self.poll.cooldown_seconds = max(ttl, 1)
        return True

    def _defer(self, seconds: int) -> None:
        self._resume_at = time.monotonic() + seconds
        self.poll.cooldown_seconds = seconds
        if self._state is not None:
            try:
                self._state.set(_HOST_KEY, str(self.poll.http_status), ex=seconds)
            except Exception:
                self.poll.state_error = 1
                logger.warning("Yahoo RSS cooldown could not be stored")

    async def _fetch_finnhub_fallback(
        self, ticker: str, *, status: int | None
    ) -> list[RawArticle]:
        """Fetch ``ticker`` news from Finnhub as a fallback.

        Returns an empty list (with a warning log) when no API key is
        configured, so the caller can keep going without raising.
        """
        if not self._finnhub_key_available():
            self.poll.fallback_missing += 1
            logger.warning(
                "Yahoo RSS returned HTTP %s for %s and FINNHUB_API_KEY is "
                "not set — no fallback available.",
                status if status is not None else "transport-error",
                ticker,
            )
            return []

        self.poll.fallback_attempted += 1
        to_date = date.today()
        from_date = to_date - timedelta(days=_FALLBACK_LOOKBACK_DAYS)
        try:
            provider = self._get_finnhub_provider()
            # ``fetch_company_news`` is a blocking HTTP call (uses
            # ``requests``); push it to a worker thread so we don't
            # stall the event loop for the rest of the crawl batch.
            news = await asyncio.to_thread(
                provider.fetch_company_news,
                ticker,
                from_date,
                to_date,
            )
            articles = [_finnhub_item_to_article(item, ticker) for item in news]
            self.poll.rejected_items += articles.count(None)
            articles = [a for a in articles if a is not None]
        except Exception as exc:
            self.poll.fallback_errors += 1
            logger.warning("Finnhub fallback failed (%s)", type(exc).__name__)
            return []

        self.poll.fallback_articles += len(articles)
        if articles:
            logger.info(
                "Yahoo RSS fallback to Finnhub succeeded for %s "
                "(status=%s, articles=%d)",
                ticker,
                status if status is not None else "transport-error",
                len(articles),
            )
        return articles

    def _finnhub_key_available(self) -> bool:
        try:
            return bool(get_settings().finnhub_api_key)
        except Exception:  # pragma: no cover - defensive
            return False

    def _get_finnhub_provider(self) -> Any:
        if self._finnhub_provider_override is not None:
            return self._finnhub_provider_override
        from app.data.providers.finnhub_provider import FinnhubProvider

        return FinnhubProvider()

    async def _fetch_one(self, ticker: str) -> list[RawArticle]:
        await self._limiter.acquire()
        assert self._client is not None
        url = YAHOO_RSS_URL
        params = {"s": ticker, "region": "US", "lang": "en-US"}
        resp = await self._client.get(url, params=params)
        resp.raise_for_status()
        return self._parse_xml(resp.text, ticker)

    def _parse_xml(self, xml_text: str, ticker: str) -> list[RawArticle]:
        """Parse an RSS-2.0 XML document into ``RawArticle`` objects."""
        root = ET.fromstring(xml_text)
        channel = root.find("channel")
        if channel is None:
            raise ValueError("Missing RSS channel")

        out: list[RawArticle] = []
        for item in channel.findall("item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            guid = (item.findtext("guid") or link).strip()
            pub = (item.findtext("pubDate") or "").strip()
            description = (item.findtext("description") or "").strip()
            author = (item.findtext("author") or item.findtext("dc:creator") or "").strip()
            published_at = _parse_rfc822_date(pub)
            if not title or not link or published_at is None:
                self.poll.rejected_items += 1
                continue

            art = RawArticle(
                source=self.source_name,
                source_id=guid or link,
                url=link,
                title=title,
                published_at=published_at,
                body=description or None,
                body_html=description or None,
                author=author or None,
                language="en",
                market="us",
                extra={"ticker": ticker.upper()},
            )
            # Auto-populate symbols from title+body.
            symbols = extract_symbols(f"{title}\n{description}", url=link)
            if ticker:
                symbols.add(_to_internal(ticker))
            art.engagement = {"symbols_extracted": sorted(symbols)}
            out.append(art)
        return out


def _finnhub_item_to_article(
    item: dict[str, Any], ticker: str
) -> RawArticle | None:
    """Convert a Finnhub company-news dict into a :class:`RawArticle`.

    Returns ``None`` if the item is missing the required fields.
    """
    headline = (item.get("headline") or "").strip()
    url = (item.get("url") or "").strip()
    if not headline or not url:
        return None

    ts = item.get("datetime")
    try:
        if type(ts) in (int, float) and ts > 0:
            published_at = datetime.fromtimestamp(ts, tz=UTC)
        elif isinstance(ts, str) and ts:
            published_at = datetime.fromisoformat(ts)
            if published_at.tzinfo is None:
                published_at = published_at.replace(tzinfo=UTC)
            published_at = published_at.astimezone(UTC)
        else:
            return None
    except (OverflowError, OSError, ValueError):
        return None

    summary = (item.get("summary") or "").strip()
    source_name = (item.get("source") or "").strip() or None
    category = (item.get("category") or "").strip() or None

    art = RawArticle(
        source=_FALLBACK_SOURCE_NAME,
        source_id=url,
        url=url,
        title=headline,
        published_at=published_at,
        body=summary or None,
        body_html=summary or None,
        author=source_name,
        language="en",
        market="us",
        extra={
            "ticker": ticker.upper(),
            "fallback_from": "yahoo_finance",
            "finnhub_category": category,
            "finnhub_source": source_name,
        },
    )
    symbols = extract_symbols(f"{headline}\n{summary}", url=url)
    if ticker:
        symbols.add(_to_internal(ticker))
    art.engagement = {"symbols_extracted": sorted(symbols)}
    return art


def _parse_rfc822_date(value: str) -> datetime | None:
    """Parse an RFC-822 / RFC-2822 date string (Yahoo format).

    Returns ``None`` on failure rather than raising. Always returns
    a UTC-aware datetime.
    """
    if not value:
        return None
    try:
        from email.utils import parsedate_to_datetime

        dt = parsedate_to_datetime(value)
        if dt is None:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except (TypeError, ValueError, OverflowError):
        return None
