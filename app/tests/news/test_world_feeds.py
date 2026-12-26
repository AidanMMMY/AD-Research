"""Public discovery links never enter article enrichment or investment scoring."""

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest
from sqlalchemy.orm import sessionmaker

from app.core import database
from app.services.news import scheduler_fetch_full_content as full
from app.services.news import scheduler_jobs, scheduler_translate_news
from app.services.news._model_loader import NewsArticle
from app.services.news.content_fetcher import ContentFetcher
from app.services.news.sentiment import scheduler_sentiment
from app.services.news.sources.global_rss_batch import GLOBAL_RSS_BATCHES, GlobalRssBatchCrawler
from app.services.news.translation_service import NewsTranslationService
from app.services.news.world_feeds import DESK_FEEDS, LINK_ONLY_SOURCES, WORLD_FEEDS


def test_desk_opt_in_is_per_source_and_uses_existing_batches(monkeypatch):
    for key, (slug, _, _, language, _) in DESK_FEEDS.items():
        source = f"global_{slug}"
        assert source in LINK_ONLY_SOURCES
        monkeypatch.delenv("NEWS_WORLD_RSS_SOURCES", raising=False)
        assert all(f.slug != slug for f in GlobalRssBatchCrawler(key).feeds)
        monkeypatch.setenv("NEWS_WORLD_RSS_SOURCES", source)
        assert [
            (f.slug, f.language) for batch in GLOBAL_RSS_BATCHES
            for f in GlobalRssBatchCrawler(batch).feeds if f"global_{f.slug}" in LINK_ONLY_SOURCES
        ] == [(slug, language)]
        assert GlobalRssBatchCrawler(key).feeds[-1].slug == slug


def test_explicit_opt_in(monkeypatch):
    monkeypatch.delenv("NEWS_WORLD_RSS_SOURCES", raising=False)
    batch = GlobalRssBatchCrawler("l")
    baseline = [f.slug for f in batch.feeds]
    assert baseline and not {f"global_{s}" for s in baseline} & LINK_ONLY_SOURCES
    monkeypatch.setenv("NEWS_WORLD_RSS_SOURCES", "*, global_mongabay, unknown")
    assert [f.slug for f in batch.feeds] == baseline + ["mongabay"]


def article_host(req):
    return {
        "https://rss.orf.at/news.xml": "orf.at",
        "https://rss.orf.at/science.xml": "science.orf.at",
    }.get(str(req.url), "elpais.com" if req.url.host == "feeds.elpais.com" else req.url.host)


def rss(host):
    now = datetime.now(UTC)
    items = []
    for i in [None, -30, 300, 4, 3, 2, 1, 1]:
        pub = format_datetime(now - timedelta(minutes=i)) if i is not None else "invalid"
        items.append(f"""<item><title>Política {i}</title><link>https://{host}/{i}</link>
            <dc:creator>Reporter</dc:creator><pubDate>{pub}</pubDate>
            <description>Not for storage</description><category>Policy</category></item>""")
    return (
        '<rss xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>'
        + "".join(items)
        + "</channel></rss>"
    )


@pytest.fixture
def opted_in(monkeypatch):
    monkeypatch.setenv("NEWS_WORLD_RSS_SOURCES", ",".join(LINK_ONLY_SOURCES))
    monkeypatch.setitem(GLOBAL_RSS_BATCHES, "l", list(WORLD_FEEDS))


async def test_bounded_discovery_and_credit(opted_in):
    seen = []

    def handler(req):
        seen.append(str(req.url))
        assert req.headers["User-Agent"].startswith("AlloyResearch/")
        return httpx.Response(200, text=rss(article_host(req)))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rows = await GlobalRssBatchCrawler("l", delay_seconds=0, client=client).fetch_recent()
    assert seen == [f[2] for f in WORLD_FEEDS]
    assert [(r.source, r.language, r.title) for r in rows] == [
        (f"global_{slug}", lang, f"Política {i}")
        for slug, _, _, lang, _ in WORLD_FEEDS
        for i in (1, 2, 3)
    ]
    for row in rows:
        assert row.body is row.body_html is None
        assert row.author == "Reporter" and row.market == "macro"
        assert row.extra["category"] == "Policy" and row.extra["feed_url"] in seen
        assert row.extra["publisher"] and row.extra["link_only"]


async def test_no_redirect_or_offsite_links(opted_in):
    seen = []

    def handler(req):
        seen.append(str(req.url))
        if len(seen) == 1:
            return httpx.Response(302, headers={"location": "https://example.invalid"})
        return httpx.Response(200, text=rss("example.invalid"))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), follow_redirects=True
    ) as client:
        assert await GlobalRssBatchCrawler("l", delay_seconds=0, client=client).fetch_recent() == []
    assert seen == [f[2] for f in WORLD_FEEDS]


async def test_link_only_through_persistence_and_pending_queues(opted_in, db_session, monkeypatch):
    factory = sessionmaker(bind=db_session.get_bind())
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(full, "SessionLocal", factory)
    monkeypatch.setattr(scheduler_sentiment.trial, "workflows", lambda: False)

    def unexpected(*args, **kwargs):
        pytest.fail("discovery invoked a downstream pipeline")

    monkeypatch.setattr(full, "fetch_full_content_for_ids", unexpected)
    monkeypatch.setattr(scheduler_translate_news, "auto_translate_for_ids", unexpected)
    monkeypatch.setattr(scheduler_sentiment, "get_redis_client", unexpected)
    monkeypatch.setattr(ContentFetcher, "_fetch_html", unexpected)
    transport = httpx.MockTransport(lambda req: httpx.Response(200, text=rss(article_host(req))))
    async with httpx.AsyncClient(transport=transport) as client:
        rows = await GlobalRssBatchCrawler("l", delay_seconds=0, client=client).fetch_recent()
    rows[0].body = "should still be discarded"
    assert scheduler_jobs._write_to_db(rows) == len(WORLD_FEEDS) * 3
    monkeypatch.delenv("NEWS_WORLD_RSS_SOURCES")
    assert scheduler_jobs._write_to_db(rows) == 0
    assert full.run_fetch_full_content()["processed"] == 0
    assert scheduler_translate_news._pending_translation_ids(db_session, 10) == []
    assert scheduler_sentiment._claim_articles(db_session, 10, None) == []
    assert scheduler_sentiment._claim_articles(db_session, 10, list(LINK_ONLY_SOURCES)) == []
    saved = db_session.query(NewsArticle).order_by(NewsArticle.id).all()
    assert len(saved) == len(WORLD_FEEDS) * 3
    for item in saved:
        assert item.author == "Reporter" and item.category == "Policy" and item.url
        assert item.body is item.summary is item.full_content is None
        assert item.sentiment_processed_at is item.importance is None
        assert not ContentFetcher(db_session).fetch(item.id, force=True).success
        translator = NewsTranslationService(db_session)
        assert translator.auto_translate(item.id)["reason"] == "link_only"
        with pytest.raises(ValueError, match="仅提供原文链接"):
            translator.translate(item.id, force=True)


def test_new_feeds_fit_hourly_job_without_reassigning_existing_feeds():
    assert set(GLOBAL_RSS_BATCHES) == set("abcdefghijkl")
    assert GLOBAL_RSS_BATCHES["l"][-len(WORLD_FEEDS):] == list(WORLD_FEEDS)
    assert len(WORLD_FEEDS) == 7


async def test_public_service_midnight_stamp_isolated(monkeypatch, opted_in):
    monkeypatch.setenv("NEWS_WORLD_RSS_SOURCES", "global_service_public_fr,global_orf_news")

    def older(req):
        names = [15 * 60, 25 * 60]
        now = datetime.now(UTC)
        return httpx.Response(200, text="<rss><channel>" + "".join(
            f"<item><title>Item {i}</title><link>https://{article_host(req)}/{i}</link>"
            f"<pubDate>{format_datetime(now - timedelta(minutes=i))}</pubDate></item>"
            for i in names
        ) + "</channel></rss>")

    async with httpx.AsyncClient(transport=httpx.MockTransport(older)) as client:
        rows = await GlobalRssBatchCrawler("l", delay_seconds=0, client=client).fetch_recent()
    assert [(a.source, a.title) for a in rows] == [("global_service_public_fr", "Item 900")]
