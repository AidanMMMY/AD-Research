"""Current AI-feed sampling, identity, local extraction and bounded fallback."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import select

from app.services.news import scheduler_fetch_full_content as drain
from app.services.news import source_reading
from app.services.news._model_loader import NewsArticle
from app.services.news.content_fetcher import ContentFetcher
from app.services.news.ingest_batch import persist_batch
from app.services.news.normalizer import NewsNormalizer
from app.services.news.sources.ai_poll import poll_feeds


async def _poll(source, xml):
    url = (
        "https://www.youtube.com/feeds/videos.xml"
        if source.startswith("yt_")
        else "https://example.org/feed"
    )
    feed = SimpleNamespace(slug=source, url=url, market="cn_a", language="zh", display_name="Test")
    crawler = SimpleNamespace(feeds=[feed], state=None, _max_items=10, _delay=0)
    transport = httpx.MockTransport(lambda req: httpx.Response(200, text=xml))
    async with httpx.AsyncClient(transport=transport) as client:
        rows = await poll_feeds(crawler, client, lambda resp: resp.text)
    return rows, crawler.outcomes[source]["diagnostics"]


@pytest.mark.asyncio
async def test_yesky_timestamp_and_relative_identity(db_session):
    native = "//news.yesky.com/hotnews/388/393388.shtml"
    xml = f"""<rss><channel>
    <item><title>标题</title><link>{native}</link><pubDate>2025-12-31 13:37:23</pubDate></item>
    <item><title>带时区</title><link>https://news.yesky.com/a.shtml</link><pubDate>2025-12-31T13:00:00-03:00</pubDate></item>
    <item><title>无时间</title><link>{native}</link></item>
    <item><title>超前</title><link>{native}</link><pubDate>2099-01-01 10:00:00</pubDate></item>
    </channel></rss>"""
    rows, stats = await _poll("cn_yesky_news", xml)
    assert stats["resolved_relative_url"] == stats["undated"] == stats["future"] == 1
    first, second = rows
    assert first.url == "https:" + native and first.source_id == native
    assert first.published_at == datetime(2025, 12, 31, 5, 37, 23, tzinfo=UTC)
    assert second.published_at == datetime(2025, 12, 31, 16, tzinfo=UTC)
    baseline, _ = await _poll("other", xml)
    assert baseline[0].published_at.hour == 13 and baseline[0].url == native
    baseline[0].source = first.source
    assert len(persist_batch(db_session, [baseline[0]])) == 1
    assert persist_batch(db_session, [first]) == {}
    assert db_session.scalar(select(NewsArticle)).url == native


@pytest.mark.asyncio
async def test_yesky_normalized_article_uses_one_html_request(db_session, monkeypatch):
    monkeypatch.setenv("NEWS_ORIGIN_PAUSE", "0")
    native = "//news.yesky.com/hotnews/388/393388.shtml"
    rows, _ = await _poll(
        "cn_yesky_news",
        f"""<rss><channel><item><title>芯片研发进度</title><link>{native}</link>
    <pubDate>2025-01-01 09:00:00</pubDate><description>研发进度摘要</description></item></channel></rss>""",
    )
    row = NewsNormalizer(db_session).normalize(rows[0])
    body = "测试材料发布了芯片开发的最新进度，逐项复核当前的产能假设。" * 12
    with (
        patch(
            "app.services.news.content_fetcher.httpx.get",
            return_value=httpx.Response(200, text="<article/>"),
        ) as request,
        patch("app.services.news.content_fetcher._extract_with_trafilatura", return_value=body),
        patch.object(ContentFetcher, "_call_jina") as reader,
        patch.object(ContentFetcher, "_extract_with_llm_tier") as model,
    ):
        assert ContentFetcher(db_session).fetch(row.id).persisted
        assert request.call_count == 1 and request.call_args.args[0] == "https:" + native
        assert row.full_content == body
        reader.assert_not_called()
        model.assert_not_called()


@pytest.mark.asyncio
async def test_video_description_preserved_without_watch_page_or_transcript(
    db_session, monkeypatch
):
    note = "本期讨论芯片制造、能源供应和行业观察。" * 35
    xml = f"""<feed xmlns="http://www.w3.org/2005/Atom" xmlns:media="http://search.yahoo.com/mrss/">
    <entry><title>设备</title><link href="https://www.youtube.com/watch?v=mock"/>
    <published>2025-01-01T00:00:00Z</published>
    <media:group><media:description>{note}</media:description></media:group></entry></feed>"""
    rows, stats = await _poll("yt_tech", xml)
    assert stats["program_notes"] == 1
    row = NewsNormalizer(db_session).normalize(rows[0])
    row.published_at = datetime.now(UTC).replace(tzinfo=None)
    db_session.commit()
    assert row.body == note and row.full_content is None
    monkeypatch.setenv("NEWS_ORIGIN_PAUSE", "0")
    with (
        patch.object(drain, "SessionLocal", return_value=db_session),
        patch.object(db_session, "close"),
        patch.object(ContentFetcher, "_fetch_html") as call,
        patch.object(ContentFetcher, "_call_jina") as reader,
        patch.object(ContentFetcher, "_extract_with_llm_tier") as model,
        patch(
            "app.config.get_settings",
            return_value=SimpleNamespace(news_content_fetch_on_ingest=True),
        ),
    ):
        assert not ContentFetcher(db_session).fetch(row.id).success
        assert drain.fetch_full_content_for_ids([row.id], time_budget_sec=5)["processed"] == 0
        assert drain.run_fetch_full_content()["processed"] == 0
        call.assert_not_called()
        reader.assert_not_called()
        model.assert_not_called()
        assert row.fulltext_attempts == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("source", "intro", "blocked"),
    [
        ("pod_allin", "00:15 Overview", True),
        ("pod_cognitiverev", "Sponsors", True),
        ("pod_allin", "Full transcript. 00:15 ", False),
        ("regular", "00:15 Overview", False),
    ],
)
async def test_only_program_guides_lose_the_full_text_badge(db_session, source, intro, blocked):
    body = intro + " Discussion about hardware supply. " * 20
    xml = f"""<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><item>
    <title>Research</title><link>https://example.org/episode</link><pubDate>2025-01-01 05:00:00</pubDate>
    <content:encoded>{body}</content:encoded></item></channel></rss>"""
    rows, _ = await _poll(source, xml)
    row = NewsNormalizer(db_session).normalize(rows[0])
    assert row.body and (row.full_content is None) == blocked
    assert (
        db_session.scalar(select(NewsArticle.id).where(source_reading.eligible_for_page_fetch()))
        is None
    ) == blocked


@pytest.mark.parametrize(
    ("source", "reason"), [("digitimes", "shorter_teaser"), ("cn_elecfans_bbs", "forum_template")]
)
def test_weaker_page_does_not_replace_material_or_retry(db_session, monkeypatch, source, reason):
    import hashlib

    monkeypatch.setenv("NEWS_ORIGIN_PAUSE", "0")
    rss = "A substantive report regarding memory supply and capacity plans. " * 8
    clip = (
        rss[:160] + "..." if source == "digitimes" else "Forum navigation and homepage links. " * 4
    )
    if source == "cn_elecfans_bbs":
        monkeypatch.setattr(
            source_reading, "_ELECFANS_TEMPLATE", hashlib.sha256(clip.strip().encode()).hexdigest()
        )
    row = NewsArticle(
        source=source,
        source_id="mock",
        title="Chip industry",
        body=rss,
        engagement={"feed_text_kind": "feed_summary"},
        url="https://example.com/a",
        url_hash="a",
        published_at=datetime.now(UTC),
    )
    db_session.add(row)
    db_session.flush()
    with (
        patch.object(ContentFetcher, "_fetch_html", return_value="<html/>") as call,
        patch("app.services.news.content_fetcher._extract_with_trafilatura", return_value=clip),
        patch.object(ContentFetcher, "_call_jina") as reader,
        patch.object(ContentFetcher, "_extract_with_llm_tier") as model,
    ):
        for _ in range(2):
            assert not ContentFetcher(db_session).fetch(row.id).success
        assert row.engagement["reading_check"]["result"] == reason
        assert {k:v for k,v in row.engagement.items() if k != "reading_check"} == {
            "feed_text_kind": "feed_summary", "feed_only_reason": reason,
            **({"reading_hold": reason} if reason == "forum_template" else {}),
        }
        assert row.full_content is None and row.body == rss
        assert source_reading.rejected_page(row, rss + " Fresh evidence here.") is None
        assert call.call_count == 1
        reader.assert_not_called()
        model.assert_not_called()
