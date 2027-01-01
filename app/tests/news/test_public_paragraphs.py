"""No browser, provider, extra network attempt or private source material."""

import hashlib
from datetime import datetime
from unittest.mock import patch

import httpx
import pytest

from app.services.news._model_loader import NewsArticle
from app.services.news.content_fetcher import ContentFetcher, _clean_jina_body
from app.services.news.public_paragraphs import visible_paragraphs

URL = "https://example.org/story"
TITLE = "Factory update"
PARTS = (
    "New contracts signed by the factory in December relate to several different production lines.",
    "The first two facilities will be upgraded ahead of the next round of trial production.",
    "The final delivery date depends on regulatory approval and no such decision has yet been made.",
)
BODY = "\n\n".join(PARTS)
HTML = f"""<html><head><link rel="canonical" href="{URL}">
<meta property="article:published_time" content="2027-01-01T08:05:00+08:00">
<script type="application/ld+json">{{"articleBody":"not visible text"}}</script></head>
<body><article><meta itemprop="isAccessibleForFree" content="true">
<h1>{TITLE}</h1><section>{"".join(f"<p>{s}</p>" for s in PARTS)}</section>
</article></body></html>"""


@pytest.fixture
def row(db_session, monkeypatch):
    monkeypatch.setenv("NEWS_ORIGIN_PAUSE", "0")
    monkeypatch.setenv("NEWS_VISIBLE_PARAGRAPHS", "1")
    article = NewsArticle(
        source="fixture",
        source_id="story",
        url_hash="story",
        url=URL,
        title=TITLE,
        body=PARTS[0][:65] + "…",
        language="en",
        published_at=datetime(2027, 1, 1, 0, 5),
    )
    db_session.add(article)
    db_session.commit()
    return article


def request(db, row, *, html=HTML, local=None, status=200, direct=True):
    fetcher = ContentFetcher(db, observe_body_markers=True)
    response = httpx.Response(
        status,
        text=html,
        request=httpx.Request("GET", URL if direct else URL + "/other"),
        headers={"Content-Type": "text/html"},
    )
    with (
        patch("app.services.news.content_fetcher.httpx.get", return_value=response) as get,
        patch("trafilatura.extract", return_value=local) as extractor,
        patch.object(fetcher, "_call_jina", return_value=None) as reader,
        patch.object(fetcher, "_extract_with_llm_tier", return_value=None) as llm,
    ):
        result = fetcher.fetch(row.id, force=True)
        get.assert_called_once()
    db.refresh(row)
    return (
        result,
        row.engagement["reading_check"],
        (extractor.call_count, reader.call_count, llm.call_count),
    )


@pytest.mark.parametrize("local", [None, TITLE, "A short paragraph."])
def test_recover_public_paragraphs_with_explicit_identity_and_end(db_session, row, local):
    result, receipt, calls = request(db_session, row, local=local)
    assert result.persisted and calls == (1, 0, 0)
    assert row.full_content == BODY and receipt["result"] == "page"
    assert receipt["sha256"] == hashlib.sha256(BODY.encode()).hexdigest()
    assert receipt["signals"]["selected_tier"] == "visible_paragraphs"
    assert receipt["signals"]["paragraphs_check"] == "matched"
    assert receipt["signals"]["probe"] == "body_probe_unusable"
    assert PARTS[-1] not in str(receipt)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (URL, URL + "/wrong"),
        (TITLE, "Another title"),
        ("08:05:00", "08:05:01"),
        ("+08:00", ""),
        ("true", "false"),
        ("isAccessibleForFree", "other"),
        ("<article>", "<article hidden>"),
        ("<section>", "<section aria-hidden='true'>"),
        ("<section>", "<section style='display:none'>"),
        ("<section>", "<section class='hidden'>"),
        ("<section>", "<section><table><tr><td>data</td></tr></table>"),
        ("<body>", "<body><article>another story</article>"),
        ("</head>", "<style>p{display: none}</style></head>"),
        ("</head>", "<link rel='Next' href='/next'></head>"),
        ("</body>", "Log in to continue</body>"),
        ("</body>", "有料会員限定</body>"),
        ("</body>", "구독</body>"),
        ("</body>", "阅读全文</body>"),
        (PARTS[-1], "This article requires a subscr&#105;ption to continue reading."),
        (PARTS[-1], "All rights reserved. Further use of these contents is prohibited."),
        (PARTS[-1], PARTS[-1][:-1] + "…"),
        (PARTS[-1], PARTS[-1][:-1]),
        ("</html>", ""),
    ],
)
def test_fail_closed_on_incomplete_or_restricted_pages(row, before, after):
    assert visible_paragraphs(HTML.replace(before, after), row, 10000)[1] is None


@pytest.mark.parametrize("kind", ["redirect", "disabled", "bad_lead", "no_lead"])
def test_unmatched_feed_and_redirect_are_not_evidence(db_session, row, monkeypatch, kind):
    if kind == "bad_lead":
        row.body = PARTS[-1]
    if kind == "no_lead":
        row.body = None
    if kind == "disabled":
        monkeypatch.setenv("NEWS_VISIBLE_PARAGRAPHS", "0")
    result, _receipt, calls = request(db_session, row, direct=kind != "redirect")
    assert not result.success and row.full_content is None and calls == (1, 1, 1)


@pytest.mark.parametrize(
    "html",
    [
        HTML.replace("true", "false"),
        HTML.replace('"articleBody":', '"isAccessibleForFree": false,"articleBody":'),
    ],
)
def test_private_marker_stops_all_tiers_before_a_nonempty_extraction(db_session, row, html):
    result, receipt, calls = request(db_session, row, html=html, local=BODY)
    assert not result.success and row.full_content is None and calls == (0, 0, 0)
    assert receipt["result"] == "access_uncertain" and "reading_hold" not in row.engagement


def test_range_response_cannot_be_locally_extracted(db_session, row):
    result, receipt, calls = request(db_session, row, status=206, local=BODY)
    assert not result.success and row.full_content is None and not calls[0]
    assert receipt["signals"]["partial_response"]


def test_llm_does_not_extract_from_truncated_input(db_session, row):
    fetcher = ContentFetcher(db_session)
    row.importance = 5
    row._reading_signals = {}
    html = HTML.replace(PARTS[-1], PARTS[-1] * 180)
    with (
        patch("app.services.news.content_fetcher._llm_extract_enabled", return_value=True),
        patch("app.services.news.content_fetcher._extract_with_llm") as extractor,
    ):
        assert fetcher._extract_with_llm_tier(row, html) is None
        assert row._reading_signals["llm_input_at_limit"]
        extractor.assert_not_called()


@pytest.mark.parametrize(
    "lead",
    [
        "The factory announced on 2027-01-01 that contracts would depend on fresh regulatory approval.",
        "2027-01-01 발표된 공장 건설 계획에는 관련 정부 부처의 인허가가 필요한 것으로 명시돼 있으며 실제 생산 시작일은 아직 확정되지 않은 상태다.",
    ],
)
def test_iso_date_does_not_erase_foreign_reporting(lead):
    assert _clean_jina_body("2027-01-01 18:00\n\n" + lead, TITLE) == lead
