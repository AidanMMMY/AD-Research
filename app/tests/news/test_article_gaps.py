"""Offline fixtures for the source audit and article gates. No source requests."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.services.news import origin_pause
from app.services.news import scheduler_fetch_full_content as drain
from app.services.news._model_loader import NewsArticle
from app.services.news.content_fetcher import ContentFetcher
from app.services.news.sources.rss_common import parse_rss_items


def add_row(db, key, source="fixture"):
    article = NewsArticle(
        source=source,
        source_id=str(key),
        url_hash=f"h-{key}",
        url=f"https://example.com/items/{key}",
        title=f"Sample {key}",
        language="en",
        published_at=datetime.now(UTC),
    )
    db.add(article)
    db.flush()
    return article


@pytest.mark.parametrize(
    "shell",
    [
        "<title>Just a moment...</title><script src='/cdn-cgi/challenge-platform/x'></script>",
        "<title>Access Denied</title><h1>Access Denied</h1><p>You don't have permission</p>",
        "<title>Security Check</title><iframe src='https://geo.captcha-delivery.com/captcha/'></iframe>",
    ],
)
def test_challenge_does_not_reach_extraction_reader_or_model(db_session, shell, monkeypatch):
    monkeypatch.setenv("NEWS_ORIGIN_PAUSE", "1")
    first, second = add_row(db_session, 1), add_row(db_session, 2)
    response = SimpleNamespace(status_code=200, text=shell, headers={"Retry-After": "7200"})
    with (
        patch.object(origin_pause, "get_redis_client") as redis,
        patch("app.services.news.content_fetcher.httpx.get", return_value=response) as get,
        patch("app.services.news.content_fetcher._extract_with_trafilatura") as extract,
        patch.object(ContentFetcher, "_call_jina") as reader,
        patch.object(ContentFetcher, "_extract_with_llm_tier") as model,
    ):
        redis.return_value.mget.return_value = [None]
        stats = drain._fetch_batch(db_session, [first, second], pace=True)
        assert stats["origin_challenge"] == stats["deferred_host"] == 1
        assert stats["processed"] == stats["failed"] == get.call_count == 1
        assert stats["origin_denied"] == stats["origin_html"] == stats["stored"] == 0
        assert first.fulltext_attempts == 1 and second.fulltext_attempts == 0
        assert first.full_content is None
        assert redis.return_value.eval.call_args.args[-1] == 7200
        extract.assert_not_called()
        reader.assert_not_called()
        model.assert_not_called()


def test_real_article_can_discuss_challenge_terms(db_session, monkeypatch):
    monkeypatch.setenv("NEWS_ORIGIN_PAUSE", "0")
    article = add_row(db_session, 3)
    body = "Security researchers review the impact of a CAPTCHA on access to public records. " * 4
    html = f"<title>Access Denied</title><article><h1>Access Denied</h1><p>{body}</p></article>"
    response = SimpleNamespace(status_code=200, text=html)
    with (
        patch("app.services.news.content_fetcher.httpx.get", return_value=response),
        patch("app.services.news.content_fetcher._extract_with_trafilatura", return_value=body),
        patch.object(ContentFetcher, "_call_jina") as reader,
        patch.object(ContentFetcher, "_extract_with_llm_tier") as model,
    ):
        stats = drain._fetch_batch(db_session, [article], pace=True)
        assert stats["local_stored"] == 1 and stats["origin_challenge"] == 0
        assert article.full_content.strip() == body.strip()
        reader.assert_not_called()
        model.assert_not_called()


@pytest.mark.parametrize(
    ("encoded", "expected", "kind"),
    [
        ("<p></p><img src='test'/>", "Readable summary", "feed_summary_recovered"),
        ("   ", "Readable summary", "feed_summary_recovered"),
        ("<p>Source text.</p>", "Source text.", "rss_encoded"),
    ],
)
def test_empty_html_does_not_erase_rss_summary(db_session, encoded, expected, kind):
    from app.services.news.normalizer import NewsNormalizer

    feed = f"""<rss xmlns:content="http://purl.org/rss/1.0/modules/content/">
    <channel><item><title>Headline</title><link>https://example.com/news</link>
    <description>Readable summary</description>
    <content:encoded><![CDATA[{encoded}]]></content:encoded>
    </item></channel></rss>"""
    [raw] = parse_rss_items(feed, source="feed", language="en")
    article = NewsNormalizer(db_session).normalize(raw)
    assert article.body == expected
    assert article.engagement["feed_text_kind"] == kind
    assert article.full_content is None and article.full_content_fetched_at is None


def test_long_recovered_summary_cannot_seed_full_content(db_session):
    from app.services.news.normalizer import NewsNormalizer

    summary = "Description says this is an excerpt. " * 20
    feed = f"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Test</title>
    <link href="https://example.com/news"/><summary>{summary}</summary>
    <content type="html">&lt;p&gt;&lt;/p&gt;</content></entry></feed>"""
    [raw] = parse_rss_items(feed, source="feed", language="en")
    article = NewsNormalizer(db_session).normalize(raw)
    assert article.body == summary.strip() and article.full_content is None
    assert article.engagement["feed_text_kind"] == "feed_summary_recovered"


def test_scheduled_aggregation_and_read_only_audit(db_session, monkeypatch):
    from datetime import timedelta

    from app.models.etl import ETLLog
    from app.services.news.world_feeds import LINK_ONLY_SOURCES
    from scripts.audit_article_gaps import audit

    monkeypatch.setenv("NEWS_ORIGIN_PAUSE", "0")
    row = add_row(db_session, 4, "public_feed")
    row.engagement = {"feed_text_kind": "rss_encoded"}
    other = add_row(db_session, 5, "other")
    other.url = "https://other.example.net/a"
    add_row(db_session, 6, next(iter(LINK_ONLY_SOURCES)))
    seed = add_row(db_session, 7, "feed")
    seed.full_content = "Candidate. " * 40
    seed.engagement = {"feed_text_kind": "feed_summary"}
    db_session.commit()
    with (
        patch.object(drain, "SessionLocal", return_value=db_session),
        patch.object(db_session, "close"),
        patch(
            "app.services.news.content_fetcher.httpx.get",
            side_effect=lambda url, **kwargs: SimpleNamespace(
                status_code=200 if "other" in url else 403, text="<html></html>"
            ),
        ),
        patch("app.services.news.content_fetcher._extract_with_trafilatura", return_value=None),
        patch.object(ContentFetcher, "_call_jina", return_value=None),
        patch.object(ContentFetcher, "_extract_with_llm_tier", return_value=None),
    ):
        result = drain.run_scheduled_fetch.__wrapped__()
    metrics = result["per_source"]
    assert metrics["article_sources"]["public_feed"]["origin_denied"] == 1
    assert metrics["article_sources"]["other"]["local_empty"] == 1
    assert metrics["scheduled"]["processed"] == 2 and result["written"] == 0
    now = datetime.now(UTC)
    for extra in (metrics, {"scheduled": {"processed": 2, "stored": 1}}):
        db_session.add(
            ETLLog(
                job_name="news_full_content_10m",
                start_time=now - timedelta(minutes=10),
                end_time=now,
                status="partial",
                extra_data={"per_source": extra},
            )
        )
    db_session.commit()
    report = audit(db_session, now)
    assert report["coverage"]["articles"] == 3 and report["index_only"] == 1
    assert report["coverage"]["gap"] == 2
    assert report["coverage"]["undated_feed_summary"] == 1
    assert report["batches"] == {
        "no_source_breakdown": 1,
        "with_source_breakdown": 1,
        "with_local_diagnostics": 1,
        "with_body_probe": 1,
        "with_candidate_window": 1,
    }
    assert report["scheduled"]["candidates_seen"] == 2
    assert report["scheduled"]["candidates_selected"] == 2
    assert report["scheduled"]["stored_beyond_first"] == 0
    assert report["scheduled_with_local_diagnostics"]["origin_html"] == 1
    assert report["scheduled_with_local_diagnostics"]["processed"] == 2
    assert report["scheduled"]["stored_per_processed"] == 0.25
    assert report["by_source"]["feed"]["scheduled"] is None
    assert report["by_source"]["public_feed"]["scheduled"]["origin_denied"] == 1
    assert report["by_source"]["other"]["scheduled"]["stored_per_processed"] == 0
    assert "example.com" not in str(report) and "Candidate." not in str(report)


@pytest.mark.parametrize(
    "page",
    [
        "<title>How CAPTCHA works</title><p>Just a moment... you don't have permission.</p>",
        "<title>Access Denied</title><h1>Access Denied</h1><p>Datadome and CAPTCHA</p>",
        "<title>Just a moment...</title><p>Poetry and portraits</p>",
        "<title>Security Check</title><form>captcha</form>",
        "<title>Security Check</title><iframe src='https://example.org/captcha/'></iframe>",
    ],
)
def test_quoted_words_widgets_and_incidental_titles_are_not_challenges(page):
    from app.services.news.content_fetcher import _is_origin_challenge

    assert not _is_origin_challenge(page)


def test_atom_body_and_link_only_source_handling():
    from app.services.news.world_feeds import LINK_ONLY_SOURCES

    feed = """<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Test</title>
    <link href="https://example.com/news"/><summary>Teaser</summary>
    <content type="html">&lt;p&gt;Source material.&lt;/p&gt;</content></entry></feed>"""
    [source] = parse_rss_items(feed, source="feed", language="en")
    [restricted] = parse_rss_items(feed, source=next(iter(LINK_ONLY_SOURCES)), language="en")
    assert source.body == "Source material."
    assert source.engagement["feed_text_kind"] == "atom_content"
    assert "feed_text_kind" not in restricted.engagement


def _microdata():
    first = "The reported backlog covers signed orders for delivery through the end of December."
    second = "A comparison with last year's shipments requires comparable delivery dates."
    return f"""<html><head><link rel="canonical" href="https://example.com/items/10">
    <meta property="article:published_time" content="2026-12-30T12:05:00+08:00"></head>
    <body><article><h1>Sample 10</h1><div itemprop="articleBody">
    <p>{first}</p><p>{second}</p>
    </div></article></body></html>"""


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("Sample 10", "Old title", "body_probe_mismatch"),
        ("12:05", "12:04", "body_probe_mismatch"),
        ("+08:00", "", "body_probe_mismatch"),
        ("example.com", "another.org", "body_probe_mismatch"),
        ("<body>", "<body><article>Other</article>", "body_probe_unusable"),
        ("<div itemprop", "<div hidden itemprop", "body_probe_restricted"),
        ("<article>", "<article aria-hidden='true'>", "body_probe_restricted"),
        ("<p>", "<p style='display:none'>", "body_probe_restricted"),
        ("<div itemprop", "<div class='is-hidden' itemprop", "body_probe_restricted"),
        ("<article>", "<article>Subscribers only", "body_probe_restricted"),
        ("<article>", "<article>Please log in", "body_probe_restricted"),
        ("<article>", "<article>请登录后继续阅读", "body_probe_restricted"),
        ("<article>", "<article>captcha", "body_probe_restricted"),
        (
            "<head>",
            '<head><script>{"isAccessibleForFree": false}</script>',
            "body_probe_restricted",
        ),
        (
            "</article>",
            "</article><div itemprop='articleBody'>Another</div>",
            "body_probe_unusable",
        ),
        ("<p>", "<p><script>var content='untrusted'</script>", "body_probe_unusable"),
        ("<p>", "<p><span hidden>Text</span>", "body_probe_restricted"),
        ("articleBody", "other", "body_probe_absent"),
    ],
)
def test_published_body_probe_is_conservative(db_session, old, new, reason):
    from app.services.news.content_fetcher import _articlebody_probe

    row = add_row(db_session, 10)
    row.published_at = datetime(2026, 12, 30, 4, 5)
    assert _articlebody_probe(_microdata().replace(old, new), row) == reason


@pytest.mark.parametrize(
    ("status", "same_url", "expected_candidate"), [(200, True, 1), (200, False, 0), (206, True, 0)]
)
def test_articlebody_probe_never_promotes_or_retries(
    db_session, monkeypatch, status, same_url, expected_candidate
):
    monkeypatch.setenv("NEWS_ORIGIN_PAUSE", "0")
    row = add_row(db_session, 10)
    row.published_at = datetime(2026, 12, 30, 4, 5)
    response = SimpleNamespace(
        status_code=status,
        text=_microdata(),
        headers={"Content-Type": "text/html"},
        url=row.url if same_url else "https://elsewhere.example.com/",
    )
    sources = {}
    with (
        patch("app.services.news.content_fetcher.httpx.get", return_value=response) as origin,
        patch("app.services.news.content_fetcher._extract_with_trafilatura", return_value=None),
        patch.object(ContentFetcher, "_call_jina", return_value=None) as reader,
        patch.object(ContentFetcher, "_extract_with_llm_tier", return_value=None) as model,
    ):
        stats = drain._fetch_batch(db_session, [row], pace=True, source_counts=sources)
        assert stats["body_probe_candidate"] == expected_candidate
        assert sources["fixture"]["body_probe_candidate"] == expected_candidate
        assert stats["local_empty"] == stats["origin_html_unstored"] == 1
        assert stats["stored"] == 0 and row.full_content is None
        assert (
            row.fulltext_attempts == origin.call_count == reader.call_count == model.call_count == 1
        )


def test_probe_ignores_script_data_unverified_markup_and_large_documents(db_session):
    from app.services.news.content_fetcher import _articlebody_probe

    row = add_row(db_session, 10)
    row.published_at = datetime(2026, 12, 30, 4, 5, tzinfo=UTC)
    assert _articlebody_probe(_microdata(), row) == "body_probe_candidate"
    assert (
        _articlebody_probe("<script type='application/ld+json'>" + _microdata() + "</script>", row)
        != "body_probe_candidate"
    )
    assert _articlebody_probe(_microdata() + "a" * 300000, row) == "body_probe_skipped"
    assert _articlebody_probe(_microdata().replace("<p>", "<a>"), row) != "body_probe_candidate"


@pytest.mark.parametrize("scheduled", [True, False])
def test_body_probe_skips_healthy_extractions_and_ingest(db_session, monkeypatch, scheduled):
    monkeypatch.setenv("NEWS_ORIGIN_PAUSE", "0")
    row = add_row(db_session, 10)
    response = SimpleNamespace(
        status_code=200, text=_microdata(), headers={"Content-Type": "text/html"}, url=row.url
    )
    healthy = "This is ordinary test text returned by the existing local extraction pipeline. " * 4
    with (
        patch("app.services.news.content_fetcher.httpx.get", return_value=response),
        patch(
            "app.services.news.content_fetcher._extract_with_trafilatura",
            return_value=healthy if scheduled else None,
        ),
        patch("app.services.news.content_fetcher._articlebody_probe") as probe,
        patch.object(ContentFetcher, "_call_jina", return_value=None),
        patch.object(ContentFetcher, "_extract_with_llm_tier", return_value=None),
    ):
        stats = drain._fetch_batch(
            db_session, [row], pace=scheduled, source_counts={} if scheduled else None
        )
        probe.assert_not_called()
    assert stats["stored"] == int(scheduled)


@pytest.mark.parametrize("atom", [False, True])
def test_long_description_remains_readable_and_eligible_for_retrieval(db_session, atom):
    from app.services.news.normalizer import NewsNormalizer

    prose = "The trial is subject to regulatory approval. " * 15
    xml = (
        f"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Test</title>
        <link href="https://example.org/a"/><summary>{prose}</summary></entry></feed>"""
        if atom else
        f"""<rss><channel><item><title>Test</title><link>https://example.org/a</link>
        <description>{prose}</description></item></channel></rss>"""
    )
    [raw] = parse_rss_items(xml, source="feed")
    article = NewsNormalizer(db_session).normalize(raw)
    assert article.body == article.summary == prose.strip()
    assert article.full_content is None and article.fulltext_attempts == 0


@pytest.mark.parametrize("atom", [False, True])
def test_nested_native_body_keeps_paragraphs_and_tails_without_widgets(db_session, atom):
    from app.services.news.normalizer import NewsNormalizer

    body = ("Lead<div xmlns='http://www.w3.org/1999/xhtml'><p>" + "公开资料。" * 110 +
            "</p><p>第二段<script>widget()</script>核验</p><p hidden='hidden'>不可读</p>"
            "<aside>相关推荐</aside><p style='display: none'>隐藏</p></div>尾注")
    xml = (
        f"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Test</title>
        <link href="https://example.org/a"/><summary>Intro</summary>
        <content type="xhtml">{body}</content></entry></feed>"""
        if atom else
        f"""<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><item>
        <title>Test</title><link>https://example.org/a</link><description>Intro</description>
        <content:encoded>{body}</content:encoded></item></channel></rss>"""
    )
    [raw] = parse_rss_items(xml, source="feed")
    article = NewsNormalizer(db_session).normalize(raw)
    assert article.full_content.startswith("Lead")
    assert article.full_content.endswith("尾注")
    assert "\n\n第二段核验" in article.full_content
    assert not any(s in article.full_content for s in ["不可读", "相关推荐", "隐藏", "widget"])


@pytest.mark.parametrize("rich", [
    '<content type="html">&lt;script&gt;tracking()&lt;/script&gt;</content>',
    '<content type="audio/mpeg">base64</content>',
    '<content src="https://example.org/no-request">nope</content>',
])
def test_atom_unreadable_does_not_erase_teaser(rich):
    xml = f"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Test</title>
    <link href="https://example.org/a"/><summary>Intro</summary>{rich}</entry></feed>"""
    [raw] = parse_rss_items(xml, source="feed")
    assert raw.body == "Intro" and raw.engagement["feed_text_kind"] == "feed_summary_recovered"


def test_rich_preview_with_read_more_does_not_close_queue(db_session):
    from app.services.news.normalizer import NewsNormalizer

    xml = f"""<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>
    <item><title>Test</title><link>https://example.org/a</link><content:encoded>
    <![CDATA[<p>It&#x2019;s only an excerpt. {"More. " * 90}</p><a>Read more →</a>]]>
    </content:encoded></item></channel></rss>"""
    [raw] = parse_rss_items(xml, source="feed")
    article = NewsNormalizer(db_session).normalize(raw)
    assert article.body.startswith("It’s")
    assert article.full_content is None and article.engagement["feed_text_kind"] == "feed_excerpt"


@pytest.mark.parametrize(
    ("full", "status", "expected"),
    [
        ("Orders rose. Correction: these are forecasts.", "cleaned",
         "Orders rose. Correction: these are forecasts."),
        ("Rejected", "failed", "Orders rose."),
        ("Orders", "cleaned", "Orders rose."),
        ("Headline", "cleaned", "Orders rose."),
        ("  ", None, "Orders rose."),
    ],
)
def test_rating_prefers_usable_content_only(full, status, expected):
    from app.services.news.sentiment.scheduler_sentiment import _rating_text

    row = SimpleNamespace(title="Headline", body="Orders rose.", summary="Short",
                          full_content=full, ai_cleanup_status=status)
    assert _rating_text(row) == expected


def test_unattempted_older_article_not_buried_below_retries(db_session, monkeypatch):
    from datetime import timedelta

    monkeypatch.setenv("NEWS_PACED_FULLTEXT", "1")
    monkeypatch.setattr(drain, "BATCH_SIZE", 1)
    monkeypatch.setattr(origin_pause, "paused", lambda hosts: set())
    for i in range(11):
        row = add_row(db_session, i)
        row.fulltext_attempts = 1
    untouched = add_row(db_session, 100)
    untouched.published_at = datetime.now(UTC) - timedelta(hours=2)
    db_session.commit()
    with (
        patch.object(drain, "SessionLocal", return_value=db_session),
        patch.object(db_session, "close"),
        patch.object(drain, "_fetch_batch", return_value=dict(drain._ZERO_STATS)) as batch,
    ):
        drain.run_fetch_full_content()
        assert batch.call_args.args[1] == [untouched]


@pytest.mark.parametrize("intro", ["2026年12月31日", "据记者了解", "据当地日报报道"])
def test_local_preserves_dateline_prose_before_rating(db_session, monkeypatch, intro):
    from app.services.news.sentiment.scheduler_sentiment import _rating_text

    monkeypatch.setenv("NEWS_ORIGIN_PAUSE", "0")
    article = add_row(db_session, 42)
    article.language = "zh"
    article.body = "仅有来源摘录"
    body = (
        intro + "，公司在年度业务说明会上披露了明年的设备采购计划。"
        "公司强调，预算尚待董事会审议，目前没有签署任何具有约束力的采购合同。"
        "实际订单仍取决于最终审批结果和设备验收进度。"
    )
    markdown = f"# {article.title}\n\n2026年12月31日 16:30\n证券日报记者 张某\n\n{body}"
    response = SimpleNamespace(status_code=200, text="<article></article>")
    with (
        patch("app.services.news.content_fetcher.httpx.get", return_value=response),
        patch("app.services.news.content_fetcher._extract_with_trafilatura", return_value=markdown),
        patch.object(ContentFetcher, "_call_jina") as reader,
        patch.object(ContentFetcher, "_extract_with_llm_tier") as model,
    ):
        stats = drain._fetch_batch(db_session, [article], source_counts={})
    assert stats["local_stored"] == stats["local_stored_with_dateline"] == 1
    db_session.refresh(article)
    assert article.full_content == _rating_text(article) == body
    reader.assert_not_called()
    model.assert_not_called()
