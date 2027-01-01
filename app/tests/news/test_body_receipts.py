"""Observe local failure causes without promoting untrusted page material."""

from datetime import UTC, datetime
from unittest.mock import patch

import httpx
import pytest

from app.services.news._model_loader import NewsArticle
from app.services.news.acceptance import page_signals
from app.services.news.content_fetcher import MAX_CONTENT_CHARS, ContentFetcher

URL = "https://example.org/item"
SHELL = '<html><head><script type="application/ld+json">{"articleBody":"fixture-secret"}</script></head><body><p>Short</p></body></html>'


@pytest.fixture
def article(db_session, monkeypatch):
    monkeypatch.setenv("NEWS_ORIGIN_PAUSE", "0")
    row = NewsArticle(
        source="fixture",
        source_id="receipt-1",
        title="Some title",
        url_hash="receipt-1",
        url=URL,
        language="en",
        published_at=datetime.now(UTC),
    )
    db_session.add(row)
    db_session.commit()
    return row


def run(db, row, *, html=SHELL, local=None, media="text/html", direct=True, fallback=None):
    response = httpx.Response(
        200,
        text=html,
        request=httpx.Request("GET", URL if direct else URL + "?fixture-secret"),
        headers={"Content-Type": media, "Set-Cookie": "fixture-secret"},
    )
    fetcher = ContentFetcher(db, observe_body_markers=True)
    with (
        patch("app.services.news.content_fetcher.httpx.get", return_value=response) as get,
        patch("trafilatura.extract") as extractor,
        patch.object(fetcher, "_call_jina", return_value=fallback) as reader,
        patch.object(fetcher, "_extract_with_llm_tier", return_value=None) as llm,
    ):
        if isinstance(local, Exception):
            extractor.side_effect = local
        else:
            extractor.return_value = local
        result = fetcher.fetch(row.id, force=True)
        get.assert_called_once()
        if "付费" in html:
            extractor.assert_not_called()
            reader.assert_not_called()
            llm.assert_not_called()
        else:
            extractor.assert_called_once()
            assert reader.call_count <= 1 and llm.call_count <= 1
    db.refresh(row)
    receipt = row.engagement["reading_check"]
    assert "fixture-secret" not in str(receipt)
    assert URL not in str(receipt)
    return result, receipt


@pytest.mark.parametrize(
    ("local", "expected", "result_code"),
    [
        (None, "no_output", "empty_extraction"),
        (RuntimeError("fixture-secret"), "extractor_error", "empty_extraction"),
        ("Some title", "cleaned_empty", "thin_or_junk"),
        ("Short article.", "short", "thin_or_junk"),
    ],
)
def test_local_failure_receipts(db_session, article, local, expected, result_code):
    result, receipt = run(db_session, article, local=local)
    assert not result.success and article.full_content is None
    info = receipt["signals"]
    assert receipt["result"] == result_code
    assert info["local"] == expected
    assert info["media"] == "html" and info["direct"] is True
    assert info["selected_tier"] == ("trafilatura" if isinstance(local, str) else "none")
    assert info["ld_body_key"] and not info["body_nodes"] and not info["article_nodes"]
    assert info["probe"] == "body_probe_absent"
    if isinstance(local, str):
        assert info["raw_chars"] == len(local) and info["clean_chars"] == receipt["chars"]


@pytest.mark.parametrize(
    ("mime", "direct", "expected"),
    [
        ("application/json", True, "json"),
        ("text/plain; charset=utf-8", True, "plain"),
        ("application/x-fixture-secret", True, "other"),
        ("", True, "missing"),
        ("text/html", False, "html"),
    ],
)
def test_mime_and_changed_url_explain_missing_probe(db_session, article, mime, direct, expected):
    result, receipt = run(db_session, article, media=mime, direct=direct)
    info = receipt["signals"]
    assert not result.success and article.full_content is None
    assert info["origin"] == "origin_html" and info["media"] == expected
    assert info["direct"] is direct and "probe" not in info


def test_local_failure_and_final_tier_do_not_overwrite_each_other(db_session, article):
    fallback = "A synthetic paragraph for the independent fallback channel. " * 4
    result, receipt = run(db_session, article, local="Short article.", fallback=fallback)
    assert result.success and result.persisted
    assert receipt["signals"]["selected_tier"] == "jina"
    assert receipt["signals"]["local"] == "short"
    assert article.full_content == fallback.strip()


def test_script_marker_never_unlocks_paid_material(db_session, article):
    html = SHELL.replace("<p>Short</p>", "<p>单篇付费 ￥28 可解锁全文</p>")
    result, receipt = run(db_session, article, html=html)
    assert not result.success and article.full_content is None
    assert receipt["result"] == "paid_wall"
    assert "local" not in receipt["signals"]


def test_structure_counters_are_bounded_and_skip_script_text():
    html = '<script>{"articleBody":"fixture-secret"}</script>'
    html += '<article><div itemprop="articleBody"><p>sample</p></div></article>' * 3
    html += " " * 400000 + SHELL
    signals = page_signals(html, "origin_html", 200)
    assert signals["sample_clipped"] and not signals["ld_body_key"]
    assert signals["article_nodes"] == signals["body_nodes"] == 2
    assert signals["paragraphs"] == 3 and "fixture-secret" not in str(signals)


def test_storage_truncation_is_distinct_from_probe_sampling(db_session, article):
    long_body = "Synthetic body with an ordinary line of text. " * 300
    result, receipt = run(db_session, article, local=long_body)
    info = receipt["signals"]
    assert result.persisted and len(article.full_content) == MAX_CONTENT_CHARS
    assert info["storage_clipped"] and not info["sample_clipped"]
    assert info["original_chars"] == len(long_body.strip())
    assert info["local"] == "candidate" and info["selected_tier"] == "trafilatura"
