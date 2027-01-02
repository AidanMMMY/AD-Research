"""Offline UK press release checks. Every fixture is synthetic."""

import json
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.core import database
from app.models.etl import ETLLog
from app.services.news import press_jobs, press_queue
from app.services.news._model_loader import NewsArticle as A
from app.services.news.ingest_batch import persist_batch
from app.services.news.press_sampling import Hold
from app.services.news.reading_evidence import eligible
from app.services.news.sources import institutional
from app.services.news.sources import uk_gov as uk

NOW = datetime(2027, 1, 2, 10, tzinfo=UTC)
STAMP = "2027-01-01T19:03:08+00:00"
TITLE = "Evidence test for news releases"
LEAD = "A first-party announcement for offline review."
SLUG = "example-release"
URL = uk.ROOT + "/government/news/" + SLUG
BODY = (
    '<div class="govspeak"><ul><li>First item.</li><li>Second item.</li></ul>'
    + "<p>"
    + "Testing the first article paragraph. " * 6
    + "</p>"
    + "<h3>Context</h3><blockquote><p>"
    + "Testing a second paragraph. " * 7
    + "</p></blockquote></div>"
)
ORG = "/government/organisations/sample"
META = {
    "format": "press_release",
    "schema-name": "news_article",
    "publishing-app": "whitehall",
    "primary-publishing-organisation": "Sample Office",
    "first-published-at": STAMP,
    "public-updated-at": STAMP,
    "content-id": "85ddbd66-daae-4b1c-8292-4018e0000000",
}
ENTRY = f"""<entry><id>tag:www.gov.uk,2005:/government/news/{SLUG}</id><title>{TITLE}</title>
<link rel="alternate" href="{URL}"/><updated>{STAMP}</updated><summary>Preview only</summary></entry>"""


def atom(entries=ENTRY):
    return f"""<feed xmlns="http://www.w3.org/2005/Atom">
      <id>tag:www.gov.uk,2005:/search/news-and-communications</id>
      <title>News and communications</title><link rel="self" href="{uk.FEED}"/>
      <author><name>HM Government</name></author>{entries}</feed>"""


def page(body=BODY, article=None):
    schema = {
        "@type": "NewsArticle",
        "name": TITLE,
        "description": LEAD,
        "articleBody": body,
        "mainEntityOfPage": {"@id": URL},
        "datePublished": STAMP,
        "dateModified": STAMP,
        "publisher": {"name": "GOV.UK", "url": uk.ROOT},
        "author": {"@type": "Organization", "name": "Sample Office", "url": uk.ROOT + ORG},
        **(article or {}),
    }
    tags = "".join(f'<meta name="govuk:{k}" content="{v}">' for k, v in META.items())
    return f"""<title>{TITLE} - GOV.UK</title>{tags}<link rel="canonical" href="{URL}">
    <main><span class="gem-c-heading__context">Press release</span>
    <h1>{TITLE}</h1><p class="gem-c-lead-paragraph">{LEAD}</p>
    <div class="gem-c-metadata"><dl><dt>From:</dt><dd><a href="{ORG}">Sample Office</a></dd>
    <dt>Published:</dt><dd>1 January 2027</dd></dl></div>
    <div class="gem-c-govspeak">{body}</div></main>
    <a href="{uk.OGL}">Open Government Licence v3.0</a>
    <script type="application/ld+json">{json.dumps(schema)}</script>"""


def parse(html, stamp=STAMP, now=NOW):
    return uk.parse(html.encode(), URL, TITLE, datetime.fromisoformat(stamp), now)


def test_collect_verified_uk_news(db_session):
    pages = {uk.FEED: atom().encode(), URL: page().encode()}
    rows, stats = institutional.collect(uk.SOURCE, pages.__getitem__, lambda ids: set(), NOW, set())
    assert stats == {"checked": 1, "held": {}, "candidates": 1}
    [row] = rows
    assert institutional.verified(row) and row.language == "en" and row.market == "macro"
    assert row.body.startswith(LEAD + "\n\nFirst item.\n\nSecond item.")
    assert row.body.endswith("Testing a second paragraph.")
    assert row.author == "Sample Office" and row.published_at == datetime.fromisoformat(STAMP)
    assert len(persist_batch(db_session, rows)) == 1
    assert not persist_batch(db_session, rows)
    saved = db_session.scalar(select(A).where(eligible(A)))
    assert (
        saved and saved.full_content == row.body and saved.engagement["extra"]["licence"] == uk.OGL
    )
    row.extra.pop("licence")
    assert not institutional.verified(row)


@pytest.mark.parametrize(
    "before,after,reason",
    [
        (
            'name="govuk:format" content="press_release"',
            'name="govuk:format" content="news_story"',
            "identity",
        ),
        ('rel="canonical"', 'rel="alternate"', "template"),
        ("<h1>", "<h1 hidden>", "visibility"),
        ("<h1>", "<h1>Another title", "title"),
        (">Sample Office<", ">Another office<", "origin"),
        (">1 January 2027<", ">2 January 2027<", "date_conflict"),
        ("Open Government Licence v3.0", "Other license", "restriction"),
        ("</main>", "© third party</main>", "restriction"),
        ("</main>", '<a rel="next">More</a></main>', "incomplete"),
        ("<h3>Context", "<h3>Another heading", "unmatched_text"),
        ("<p>Testing", "<p hidden>Testing", "visibility"),
        ('"name": "Evidence', '"name": "Another", "name": "Evidence', "template"),
    ],
)
def test_reject_conflicting_page(before, after, reason):
    with pytest.raises(Hold, match=reason):
        parse(page().replace(before, after, 1))


@pytest.mark.parametrize(
    "extra",
    ['<img src="x">', "<table></table>", '<a href="/doc.pdf">PDF</a>', "<script>test</script>"],
)
def test_no_partial_uk_details(extra):
    with pytest.raises(Hold, match="mixed"):
        parse(page().replace("<h3>", extra + "<h3>", 1))


def test_no_stale_updated_or_clipped_evidence():
    with pytest.raises(Hold, match="date_conflict"):
        parse(page(), now=NOW + timedelta(days=8))
    with pytest.raises(Hold, match="date_conflict"):
        parse(page(article={"dateModified": "2027-01-02T03:01:40+00:00"}))
    with pytest.raises(Hold, match="evidence_limit"):
        parse(page(BODY.replace("Context", "Many words. " * 1000)))
    with pytest.raises(Hold, match="unmatched_text"):
        parse(page(article={"articleBody": BODY.replace("First item.", "A different one.")}))


def test_local_date_uses_british_summer_time():
    summer = "2026-06-30T23:59:00+00:00"
    html = page().replace(STAMP, summer).replace("1 January 2027", "1 July 2026")
    assert parse(html, summer, datetime(2026, 7, 1, tzinfo=UTC)).published_at.day == 30


def test_no_offsite_conflicting_or_deferred_reads():
    entries = ENTRY + ENTRY + ENTRY.replace(uk.ROOT, "https://elsewhere.example")
    entries += ENTRY.replace(SLUG, "known") + ENTRY.replace(SLUG, "deferred")
    seen = []

    def read(url):
        seen.append(url)
        return atom(entries).encode()

    rows, stats = uk.collect(read, lambda ids: {"known"}, NOW, {"deferred"})
    assert not rows and seen == [uk.FEED] and stats["held"] == {SLUG: "identity"}
    with pytest.raises(Hold, match="xml"):
        uk.entries(b"<!DOCTYPE test><feed/>", NOW, {})


def test_uk_host_pinning_and_limit(monkeypatch, db_session):
    monkeypatch.setattr(
        press_queue.socket, "getaddrinfo", lambda *a: [(0, 0, 0, "", ("127.0.0.1", 443))]
    )
    with pytest.raises(Hold, match="unsafe"):
        press_queue.DirectoryReader(uk.FEED)(uk.FEED)
    with pytest.raises(Hold, match="unsafe"):
        press_queue.DirectoryReader("https://other.gov.uk/")("https://other.gov.uk/")
    entries = "".join(ENTRY.replace(SLUG, SLUG + str(i)) for i in range(8))
    pages = {uk.FEED: atom(entries).encode()}
    pages.update({URL + str(i): page().replace(SLUG, SLUG + str(i)).encode() for i in range(4)})
    rows, stats = uk.collect(pages.__getitem__, lambda ids: set(), NOW, set())
    assert len(rows) == stats["checked"] == 4
    assert uk.without_repeats(db_session, rows, stats) == [rows[0]]
    assert len(stats["held"]) == 3 and set(stats["held"].values()) == {"repeat_text"}
    assert len(persist_batch(db_session, [rows[0]])) == 1
    rows[1].extra["original_sha256"] = "9" * 64
    rows[2].extra["content_id"] = "another-id"
    assert not uk.without_repeats(db_session, rows[1:], stats)
    assert stats["held"][rows[1].source_id] == "version_conflict"
    assert stats["held"][rows[2].source_id] == "repeat_text"


def test_uk_scheduler_denial_pauses_publisher(db_session, monkeypatch):
    sessions = sessionmaker(bind=db_session.get_bind())
    monkeypatch.setattr(press_jobs, "SessionLocal", sessions)
    monkeypatch.setattr(database, "SessionLocal", sessions)
    monkeypatch.setattr(press_jobs, "redis_lock", lambda *a, **kw: nullcontext(True))
    monkeypatch.setattr(press_jobs, "get_redis_client", lambda: None)
    monkeypatch.setenv("NEWS_INSTITUTIONAL_RELEASES", "1")
    monkeypatch.setenv("UK_GOV_NEWS_ENABLED", "1")
    visited = []

    def deny(self, url):
        visited.append(url)
        raise Hold("access")

    monkeypatch.setattr(press_queue.DirectoryReader, "__call__", deny)
    assert press_jobs.poll_institution(uk.SOURCE)["press"]["stop"] == "access"
    assert press_jobs.poll_institution(uk.SOURCE)["skip_reason"] == "publisher_pause"
    receipt = db_session.scalar(select(ETLLog).where(ETLLog.job_name == "news_uk_gov_news_6h"))
    assert receipt.extra_data["press"]["stop"] == "access" and receipt.status == "failed"
    monkeypatch.setenv("UK_GOV_NEWS_ENABLED", "0")
    assert press_jobs.poll_institution(uk.SOURCE)["skip_reason"] == "disabled"
    assert visited == [uk.FEED]
