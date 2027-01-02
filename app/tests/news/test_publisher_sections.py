"""Synthetic templates only; tests make no requests and do not send text to a model."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import httpx
import pytest

from app.services.news import scheduler_fetch_full_content as drain
from app.services.news._model_loader import NewsArticle
from app.services.news.content_fetcher import ContentFetcher
from app.services.news.publisher_sections import public_section

WHEN = datetime(2027, 1, 2, 7, 18, 10)
EPOCH = int(WHEN.replace(tzinfo=UTC).timestamp())
URL = "https://www.donga.com/news/Inter/article/all/20270102/12345678/1"
PARTS = [
    f"{n}월의 항구 교통량 자료는 지난해보다 증가했다. " * 4 + "비용은 아직 확인되지 않았다."
    for n in (1, 2, 3)
]
BYLINE = "(서울=뉴스1)"
PROSE = "\n\n".join([*PARTS, BYLINE])
KOREAN = f"""<html><head><link rel="canonical" href="{URL}">
<meta property="article:published_time" content="2027-01-02T16:18:10+09:00"></head>
<body><main id="contents"><h1>항구 소식</h1><article>공유하기</article>
<div class="view_body"><div class="main_view"><section class="news_view">
<figure class="img_cont"><img src="pic"><figcaption>사진</figcaption></figure>
{PARTS[0]}<br><br><div class="view_m_adA"><script>ad()</script></div>
{PARTS[1]}<br>{PARTS[2]}<br>{BYLINE}</section><div class="article_end"></div>
<aside>다른 뉴스</aside></div></div></main></body></html>"""
FLASH = "最新消息，首批样品已送检，检测结果预计下周公布。（界面快报）"
JIEMIAN = f"""<html><head><title>样品已送检|界面新闻 · 快讯</title></head><body>
<div class="article-view"><h1>样品已送检</h1>
<div class="article-info"><span data-article-publish-time="{EPOCH}"></span></div>
<div class="article-main"><div class="article-content"><p><span>{FLASH}</span></p>
<div class="newsflash-company"></div></div></div>
<div class="opt-praise" data-id="123"></div><div class="opt-collect" data-id="123"></div>
</div></body></html>"""


def article(source):
    ko = source == "global_donga"
    return NewsArticle(
        source=source,
        source_id=source,
        url_hash=source,
        url=URL if ko else "https://www.jiemian.com/article/123.html",
        title="항구 소식" if ko else "样品已送检",
        published_at=WHEN,
        body=PARTS[0] + "…" if ko else None,
        language="ko" if ko else "zh",
    )


@pytest.fixture(autouse=True)
def switches(monkeypatch):
    monkeypatch.setenv("NEWS_ORIGIN_PAUSE", "0")
    monkeypatch.setenv("NEWS_VISIBLE_PARAGRAPHS", "1")
    monkeypatch.setenv("NEWS_PUBLISHER_SECTIONS", "1")


def fetch(db, row, html, local, *, scheduled=True, direct=True):
    db.add(row)
    db.commit()
    response = httpx.Response(
        200,
        text=html,
        request=httpx.Request("GET", row.url if direct else row.url + "/other"),
        headers={"Content-Type": "text/html"},
    )
    counters = {} if scheduled else None
    with (
        patch("app.services.news.content_fetcher.httpx.get", return_value=response) as origin,
        patch("trafilatura.extract", return_value=local) as extractor,
        patch.object(ContentFetcher, "_call_jina", return_value=None) as reader,
        patch.object(ContentFetcher, "_extract_with_llm_tier", return_value=None) as model,
    ):
        stats = drain._fetch_batch(db, [row], pace=scheduled, source_counts=counters)
        origin.assert_called_once()
    db.refresh(row)
    return stats, counters, (extractor.call_count, reader.call_count, model.call_count)


@pytest.mark.parametrize("scheduled", [True, False])
@pytest.mark.parametrize(
    "source, html, local, expected, method, code",
    [
        ("global_donga", KOREAN, "공유하기", PROSE, "publisher_prose", "page"),
        ("jiemian", JIEMIAN, FLASH, FLASH, "publisher_flash", "flash"),
    ],
)
def test_verified_public_template(
    db_session, scheduled, source, html, local, expected, method, code
):
    row = article(source)
    stats, counters, calls = fetch(db_session, row, html, local, scheduled=scheduled)
    assert calls == (1, 0, 0)
    assert row.full_content == expected and row.fulltext_attempts == 0
    receipt = row.engagement["reading_check"]
    assert receipt["signals"]["selected_tier"] == method
    assert receipt["result"] == code and expected not in str(receipt)
    assert stats["local_short_or_junk"] == stats["stored"] == stats[f"{method}_stored"] == 1
    assert stats["local_stored"] == stats["origin_html_unstored"] == 0
    if scheduled:
        assert counters[source][f"{method}_stored"] == 1


@pytest.mark.parametrize(
    "old,new",
    [
        (URL, URL + "/other"),
        ("16:18:10", "16:18:11"),
        ("16:18:10", "not-a-time"),
        ("항구 소식", "소식"),
        ("article_end", "more"),
        (BYLINE, ""),
        (PARTS[0], PARTS[1]),
        ("<br>", "<table><tr><td>2</td></tr></table>"),
        ("<br>", "<div>로그인 후</div>"),
        ("</section>", "</section>누락"),
        ("<img", "누락<img"),
        ("<h1>", "<h1 hidden>"),
        ("<br>", "<br>유료"),
        ("<br>", "<br>下转第2版"),
        ('class="view_body"', 'hidden class="view_body"'),
        ("</head>", '<link rel="next" href="2"></head>'),
        ("</html>", ""),
        ("</head>", '<meta name="robots" content="nosnippet"></head>'),
    ],
)
def test_prose_is_not_reconstructed_from_mixed_or_incomplete_pages(old, new):
    assert (
        public_section(KOREAN.replace(old, new), article("global_donga"), "공유하기", 10000) is None
    )


@pytest.mark.parametrize(
    "old,new",
    [
        ("· 快讯", "· 专题"),
        ('data-id="123"', 'data-id="456"'),
        (str(EPOCH), str(EPOCH + 1)),
        ("<p>", "<p>先前判断。</p><p>"),
        ("<span>", "<span hidden>"),
        ("</p>", "尚待核实。</p>"),
        ("newsflash-company", "more"),
        ("opt-collect", "opt-praise"),
        ("article-content", "article-preview"),
        ("</head>", '<script>{"isAccessibleForFree":false}</script></head>'),
        ("</head>", "<style>.article-content{display:none}</style></head>"),
    ],
)
def test_short_article_needs_complete_public_flash_identity(old, new):
    assert public_section(JIEMIAN.replace(old, new), article("jiemian"), FLASH, 10000) is None


@pytest.mark.parametrize(
    "case", ["redirect", "feature_off", "wrong_host", "wrong_feed", "wrong_text"]
)
def test_declines_unverified_flash(db_session, monkeypatch, case):
    row = article("jiemian")
    if case == "wrong_host":
        row.url = row.url.replace(".com/", ".com.example.org/")
    if case == "wrong_feed":
        row.body = "另一条更长的报道，和这篇稿件的事实没有联系，不能用来确认正文。"
    if case == "feature_off":
        monkeypatch.setenv("NEWS_PUBLISHER_SECTIONS", "0")
    stats, _, _ = fetch(
        db_session,
        row,
        JIEMIAN,
        FLASH[:-5] if case == "wrong_text" else FLASH,
        direct=case != "redirect",
    )
    assert not stats["stored"] and row.full_content is None


def test_access_uncertainty_updates_clock_and_defers_only_that_url(db_session):
    row = article("jiemian")
    html = JIEMIAN.replace("</head>", '<script>{"isAccessibleForFree":false}</script></head>')
    stats, counters, calls = fetch(db_session, row, html, FLASH)
    assert calls == (0, 0, 0) and row.fulltext_attempts == 1 and row.ai_cleaned_at
    assert stats["access_uncertain"] == counters[row.source]["access_uncertain"] == 1
    receipt = row.engagement["reading_check"]
    assert receipt["result"] == "access_uncertain" and "reading_hold" not in row.engagement
    last = row.ai_cleaned_at.replace(tzinfo=UTC)
    rows = [
        (1, row.url, 1, last, receipt["result"]),
        (2, row.url + "2", 2, last, receipt["result"]),
        (3, row.url + "3", 1, last, "empty_extraction"),
    ]
    assert drain._paced_ids(rows, last + timedelta(hours=1), stats) == [3]
    assert stats["deferred_access_retry"] == 2
    assert drain._paced_ids(rows, last + timedelta(hours=6)) == [1, 3]
    assert drain._paced_ids(rows, last + timedelta(hours=24)) == [1, 2, 3]


def test_scheduled_sql_defers_uncertain_access_without_host_blacklist(db_session, monkeypatch):
    monkeypatch.setenv("NEWS_PACED_FULLTEXT", "1")
    normal = article("jiemian")
    uncertain = article("jiemian")
    uncertain.source_id = uncertain.url_hash = "different"
    uncertain.url = "https://www.jiemian.com/article/456.html"
    for row in (normal, uncertain):
        row.published_at = datetime.now(UTC) - timedelta(hours=3)
        row.ai_cleaned_at = datetime.now(UTC) - timedelta(hours=1)
        row.fulltext_attempts = 1
    normal.engagement = {"reading_check": {"result": "empty_extraction"}}
    uncertain.engagement = {"reading_check": {"result": "access_uncertain"}}
    db_session.add_all([normal, uncertain])
    db_session.commit()
    with (
        patch.object(drain, "SessionLocal", return_value=db_session),
        patch.object(db_session, "close"),
        patch.object(drain, "_fetch_batch", return_value=dict(drain._ZERO_STATS)) as batch,
    ):
        stats = drain.run_fetch_full_content()
    assert batch.call_args.args[1] == [normal]
    assert stats["candidates_seen"] == 2
    assert stats["deferred_access_retry"] == stats["deferred_retry"] == 1


def test_publisher_recovery_counts_only_after_commit(db_session):
    row = article("jiemian")
    db_session.add(row)
    db_session.commit()
    response = httpx.Response(
        200,
        text=JIEMIAN,
        request=httpx.Request("GET", row.url),
        headers={"Content-Type": "text/html"},
    )
    counters = {}
    with (
        patch("app.services.news.content_fetcher.httpx.get", return_value=response),
        patch("trafilatura.extract", return_value=FLASH),
        patch.object(ContentFetcher, "_call_jina", return_value=None),
        patch.object(ContentFetcher, "_extract_with_llm_tier", return_value=None),
        patch.object(db_session, "commit", side_effect=RuntimeError("example")),
    ):
        stats = drain._fetch_batch(db_session, [row], source_counts=counters)
    db_session.refresh(row)
    assert not row.full_content
    assert stats["stored"] == stats["publisher_flash_stored"] == 0
    assert counters["jiemian"]["publisher_flash_stored"] == 0


@pytest.mark.parametrize("tail", ["", "\n\n原创新闻来源：界面新闻", "\n\n下转第二版。"])
def test_medium_dispatch_is_readable_only_on_exact_template_match(db_session, tail):
    from app.services.news.reading_evidence import reason

    row = article("jiemian")
    body = FLASH * 4
    html = JIEMIAN.replace(FLASH, body)
    stats, _, calls = fetch(db_session, row, html, body + tail)
    assert calls == (1, 0, 0) and stats["stored"] == 1
    if "下转" in tail:
        assert row.full_content == body + tail and reason(row) == "truncated"
        assert stats["publisher_flash_stored"] == 0
    else:
        assert row.full_content == body and reason(row) == "publisher_flash"
        assert stats["publisher_flash_stored"] == 1
        assert stats["local_stored"] == 0
