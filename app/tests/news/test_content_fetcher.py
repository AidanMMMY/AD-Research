"""Unit tests for :mod:`app.services.news.content_fetcher`.

We exercise the three interesting branches:

1. **Empty / missing rows** — return ``success=False`` without ever
   calling Jina.
2. **Fresh cache hit** — the stored body is recent enough that we
   must not re-fetch.
3. **Cache miss + successful Jina** — we record the body and the
   ``full_content_fetched_at`` timestamp.
4. **Cache miss + Jina failure** — we bubble a structured ``error``
   and leave the row untouched (Jina errors are not persisted as
   content).

We stub :func:`httpx.get` rather than running a real server.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.services.news._model_loader import (
    NewsArticle,
    load_news_models,
)
from app.services.news.content_fetcher import (
    CACHE_TTL,
    JINA_READER_URL,
    ContentFetcher,
    _extract_with_llm,
    _html_to_text,
    _JinaError,
)
from app.services.news.crawler.types import RawArticle
from app.services.news.normalizer import NewsNormalizer

# Force the model loader to materialise now so we can use ``NewsArticle``
# against an in-memory SQLite schema.
load_news_models()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def db_session():
    engine = create_engine(
        "sqlite:///:memory:",
        echo=False,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session_local = sessionmaker(bind=engine)
    session = session_local()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def seeded_article(db_session):
    normalizer = NewsNormalizer(db_session)
    raw = RawArticle(
        source="xinhua_rss",
        url="https://example.com/articles/abc",
        title="Headline",
        published_at=datetime.now(tz=UTC),
        body="A short blurb.",
    )
    article = normalizer.normalize(raw)
    db_session.commit()
    assert article is not None and article.id is not None
    return article


def _fake_response(text: str, status_code: int = 200) -> SimpleNamespace:
    return SimpleNamespace(status_code=status_code, text=text)


@pytest.fixture(autouse=True)
def _no_html_tier():
    """Skip the direct-HTML (trafilatura) tier by default.

    The legacy tests in this module mock ``httpx.get`` for the Jina
    call only; the tiered fetcher would otherwise hit the mock with the
    raw page URL first. Tests that exercise the local / LLM tiers patch
    ``_fetch_html`` themselves and therefore override this fixture.
    """
    with patch.object(ContentFetcher, "_fetch_html", return_value=None):
        yield


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_fetch_missing_article(db_session) -> None:
    fetcher = ContentFetcher(db_session)
    result = fetcher.fetch(999_999)
    assert result.success is False
    assert result.cached is False
    assert "not found" in (result.error or "")


def test_fetch_empty_url(db_session, seeded_article) -> None:
    seeded_article.url = ""
    result = ContentFetcher(db_session).fetch(seeded_article.id)
    assert result.success is False
    assert "no url" in (result.error or "")


def test_fetch_uses_fresh_cache(db_session, seeded_article) -> None:
    body = "Fully cached body that should not trigger a network call."
    seeded_article.full_content = body
    seeded_article.full_content_fetched_at = datetime.now(tz=UTC)
    db_session.commit()

    with patch(
        "app.services.news.content_fetcher.httpx.get"
    ) as mocked_get:
        result = ContentFetcher(db_session).fetch(seeded_article.id)

    assert result.success is True
    assert result.cached is True
    assert result.content == body
    mocked_get.assert_not_called()


def test_fetch_stale_cache_triggers_request(db_session, seeded_article) -> None:
    seeded_article.full_content = "old content"
    seeded_article.full_content_fetched_at = (
        datetime.now(tz=UTC) - CACHE_TTL - timedelta(minutes=5)
    )
    db_session.commit()

    fake_md = (
        "# fresh markdown\n\n"
        "Hello world. This body is intentionally long so the cleaned text "
        "stays above the minimum body-length guard."
    )
    with patch(
        "app.services.news.content_fetcher.httpx.get",
        return_value=_fake_response(fake_md),
    ) as mocked_get:
        result = ContentFetcher(db_session).fetch(seeded_article.id)

    assert result.success is True
    assert result.cached is False
    assert result.content == fake_md
    assert result.persisted
    mocked_get.assert_called_once()
    expected_url = f"{JINA_READER_URL}/{seeded_article.url}"
    assert mocked_get.call_args.args[0] == expected_url

    # Persisted to DB
    db_session.refresh(seeded_article)
    assert seeded_article.full_content == fake_md
    assert seeded_article.full_content_fetched_at is not None


def test_fetch_truncates_oversized_body(db_session, seeded_article) -> None:
    from app.services.news.content_fetcher import MAX_CONTENT_CHARS

    huge = "x" * (MAX_CONTENT_CHARS + 500)
    with patch(
        "app.services.news.content_fetcher.httpx.get",
        return_value=_fake_response(huge),
    ):
        result = ContentFetcher(db_session).fetch(seeded_article.id)

    assert result.success is True
    assert result.content is not None
    # Truncation marker at the bottom adds a few more chars.
    assert len(result.content) <= MAX_CONTENT_CHARS + 80
    assert "已截断" in result.content


def test_fetch_handles_jina_http_error(db_session, seeded_article) -> None:
    with patch(
        "app.services.news.content_fetcher.httpx.get",
        return_value=_fake_response("rate limited", status_code=429),
    ):
        result = ContentFetcher(db_session).fetch(seeded_article.id)

    assert result.success is False
    assert result.cached is False
    assert "429" in (result.error or "")
    # Row untouched
    db_session.refresh(seeded_article)
    assert seeded_article.full_content is None


def test_fetch_handles_network_timeout(db_session, seeded_article) -> None:
    import httpx

    with patch(
        "app.services.news.content_fetcher.httpx.get",
        side_effect=httpx.TimeoutException("boom"),
    ):
        result = ContentFetcher(db_session).fetch(seeded_article.id)

    assert result.success is False
    assert "timeout" in (result.error or "").lower()


def test_force_flag_bypasses_cache(db_session, seeded_article) -> None:
    seeded_article.full_content = "fresh enough"
    seeded_article.full_content_fetched_at = datetime.now(tz=UTC)
    db_session.commit()

    fake_md = (
        "# re-fetched markdown body\n\n"
        "More body content here, padded with enough extra text to clear "
        "the minimum body-length guard after cleanup."
    )
    with patch(
        "app.services.news.content_fetcher.httpx.get",
        return_value=_fake_response(fake_md),
    ):
        result = ContentFetcher(db_session).fetch(seeded_article.id, force=True)

    assert result.success is True
    assert result.cached is False
    assert result.content == fake_md


def test_invalidate_clears_cache(db_session, seeded_article) -> None:
    seeded_article.full_content = "old"
    seeded_article.full_content_fetched_at = datetime.now(tz=UTC)
    db_session.commit()

    ok = ContentFetcher(db_session).invalidate(seeded_article.id)
    assert ok is True
    db_session.refresh(seeded_article)
    assert seeded_article.full_content is None
    assert seeded_article.full_content_fetched_at is None


# ---------------------------------------------------------------------------
# Endpoint smoke
# ---------------------------------------------------------------------------

@pytest.fixture
def fastapi_client(db_session, seeded_article):
    """Mount the news router with auth + DB overridden so we can hit
    ``POST /news/{id}/fetch-content`` without spinning up Postgres.
    """
    from fastapi import FastAPI

    from app.api import deps
    from app.api.v1 import news as news_module

    # Auth override → return a dummy user.
    def _fake_user():
        return SimpleNamespace(username="tester")

    # DB override → return our in-memory session.
    def _get_db():
        try:
            yield db_session
        finally:
            pass

    app_root = FastAPI()
    # Some news routes use the literal "" path, which FastAPI rejects
    # at include_router time when the router prefix is also "". Mount
    # the router under a non-empty prefix instead.
    app_root.include_router(news_module.router, prefix="/news")

    app_root.dependency_overrides[deps.get_current_user] = _fake_user
    app_root.dependency_overrides[deps.get_db] = _get_db

    with TestClient(app_root) as client:
        yield client


def test_fetch_endpoint_success(fastapi_client, seeded_article) -> None:
    fake_md = (
        "# hello\n\n"
        "markdown body with enough additional text to pass the minimum "
        "body-length guard once the cleanup has run."
    )
    with patch(
        "app.services.news.content_fetcher.httpx.get",
        return_value=_fake_response(fake_md),
    ):
        resp = fastapi_client.post(
            f"/news/{seeded_article.id}/fetch-content"
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert body["cached"] is False
    assert body["content"] == fake_md


def test_fetch_endpoint_missing_article(fastapi_client) -> None:
    resp = fastapi_client.post("/news/424242/fetch-content")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Deterministic Jina extraction (M22-3 follow-up, 2026-07-11)
# ---------------------------------------------------------------------------
#
# ``ContentFetcher`` no longer asks DeepSeek to extract the article body.
# Instead it parses the structured Jina response, strips the repeated title
# and metadata, and de-duplicates paragraphs. The tests below pin the new
# behaviour so the old ``<think>`` / duplicate-title / no-body regressions
# cannot come back.


def _seed_full_text_article(db_session, body: str = "x" * 200) -> NewsArticle:
    """Create a row without ``full_content`` so the fetcher is forced
    to call Jina and run the deterministic cleanup.

    ``importance=4`` keeps the 2026-10-12 tier-3 importance gate
    (default 3) open so the LLM-fallback tests keep exercising that tier.
    """
    normalizer = NewsNormalizer(db_session)
    raw = RawArticle(
        source="xinhua_rss",
        url="https://example.com/articles/cleanup",
        title="Cleanup test article",
        published_at=datetime.now(tz=UTC),
        body=body,
    )
    article = normalizer.normalize(raw)
    article.importance = 4
    db_session.commit()
    return article


def _jina_structured(title: str, published: str, markdown: str) -> str:
    return (
        f"Title: {title}\n"
        f"URL Source: https://example.com/articles/abc\n"
        f"Published Time: {published}\n"
        f"Markdown Content:\n"
        f"{markdown}"
    )


def test_fetch_extracts_markdown_content_section(db_session) -> None:
    """Jina's plain-text response contains a ``Markdown Content:`` section."""
    article = _seed_full_text_article(db_session)
    markdown = "\n".join([
        "# Real body",
        "",
        "Paragraph one contains enough text to pass the minimum body-length "
        "threshold after the title and metadata have been stripped.",
        "",
        "Paragraph two is also reasonably long so the cleaned result is "
        "recognised as a real article body.",
    ])
    raw = _jina_structured(article.title, "2026-07-11 15:59", markdown)

    with patch(
        "app.services.news.content_fetcher.httpx.get",
        return_value=_fake_response(raw),
    ):
        result = ContentFetcher(db_session).fetch(article.id, force=True)

    assert result.success is True
    assert result.cached is False
    assert result.ai_cleanup_status == "cleaned"
    assert "Paragraph one" in result.content
    assert "Markdown Content:" not in (result.content or "")
    assert "Title:" not in (result.content or "")


def test_fetch_strips_repeated_title_and_metadata(db_session) -> None:
    """The body should not contain the article title or the date/source line."""
    article = _seed_full_text_article(db_session)
    title = article.title
    markdown = (
        f"\n# {title}\n\n"
        "2026年07月11日 15:59 21世纪经济报道\n\n"
        "真正正文开始。这是一段足够长的正文内容，用来确保清理后的长度可以通过最小阈值检查，"
        "并且仍然包含清晰的中文语义，让测试能够验证正文已经被正确提取。"
        "这里再补充一句，进一步保证清理后的正文长度稳定超过最小正文长度阈值。"
    )
    raw = _jina_structured(title, "2026-07-11 15:59", markdown)

    with patch(
        "app.services.news.content_fetcher.httpx.get",
        return_value=_fake_response(raw),
    ):
        result = ContentFetcher(db_session).fetch(article.id, force=True)

    assert result.success is True
    assert result.ai_cleanup_status == "cleaned"
    assert result.content is not None
    assert title not in result.content
    assert "2026年07月11日" not in result.content
    assert "21世纪经济报道" not in result.content
    assert "真正正文开始" in result.content


def test_fetch_removes_think_tags_from_raw(db_session) -> None:
    """Any residual ``<think>`` block (from an LLM or upstream source) is removed."""
    article = _seed_full_text_article(db_session)
    markdown = (
        "<think> The model is thinking... </think>\n\n"
        "正文内容。"
        "这一段正文故意写得长一点，确保清理后的长度可以通过最小正文长度阈值，"
        "从而完整测出 think 标签过滤之后还能拿到正文。"
        "再补充一句正文，进一步保证清理后的长度稳定超过阈值。"
    )
    raw = _jina_structured(article.title, "2026-07-11", markdown)

    with patch(
        "app.services.news.content_fetcher.httpx.get",
        return_value=_fake_response(raw),
    ):
        result = ContentFetcher(db_session).fetch(article.id, force=True)

    assert result.success is True
    assert result.ai_cleanup_status == "cleaned"
    assert result.content is not None
    assert "<think>" not in result.content
    assert "</think>" not in result.content
    assert "The model is thinking" not in result.content
    assert "正文内容" in result.content


def test_fetch_marks_failed_when_cleaned_body_too_short(db_session) -> None:
    """If Jina only returns the title and date, the cleanup marks failure and the raw title+date is NOT cached."""
    article = _seed_full_text_article(db_session)
    title = article.title
    # This reproduces the user-reported bug: title + date but no real body.
    markdown = f"# {title}\n\n2026年07月11日 15:59 21世纪经济报道\n"
    raw = _jina_structured(title, "2026-07-11 15:59", markdown)

    with patch(
        "app.services.news.content_fetcher.httpx.get",
        return_value=_fake_response(raw),
    ):
        result = ContentFetcher(db_session).fetch(article.id, force=True)

    # The extraction is reported as a failure so the UI does not render
    # the useless title+date as the full content.
    assert result.success is False
    assert result.ai_cleanup_status == "failed"
    assert result.error and "Jina" in result.error
    # The fallback content is the article summary/body, not raw Jina.
    assert result.content is not None
    assert result.content != title  # not just the title repeated

    # The raw title+date is NOT persisted on the row.
    db_session.refresh(article)
    assert article.full_content is None
    assert article.ai_cleanup_status == "failed"
    assert article.ai_cleaned_at is not None


def test_fetch_de_duplicates_repeated_paragraphs(db_session) -> None:
    """Some sites render the same paragraph twice; keep only one copy."""
    article = _seed_full_text_article(db_session)
    para = "这是一段重要的正文内容，不应该重复出现。我们特意把它写长一点，保证清理后的整体长度可以通过最小正文长度阈值。"
    markdown = f"\n{para}\n\n{para}\n\n第二段不同的内容，也需要足够长以避免被误判为无正文。"
    raw = _jina_structured(article.title, "2026-07-11", markdown)

    with patch(
        "app.services.news.content_fetcher.httpx.get",
        return_value=_fake_response(raw),
    ):
        result = ContentFetcher(db_session).fetch(article.id, force=True)

    assert result.success is True
    assert result.ai_cleanup_status == "cleaned"
    assert result.content is not None
    # Should appear only once.
    assert result.content.count("这是一段重要的正文内容") == 1
    assert "第二段不同的内容" in result.content


def test_fetch_article_dict_exposes_ai_cleanup_fields(
    fastapi_client, seeded_article
) -> None:
    """The article detail endpoint must serialise the two new fields
    so the frontend banner can render."""
    resp = fastapi_client.get(f"/news/{seeded_article.id}")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # Both fields are present, both may be ``null`` for an article
    # the scheduler never reached.
    assert "ai_cleaned_at" in body
    assert "ai_cleanup_status" in body
    assert body["ai_cleanup_status"] is None
    assert body["ai_cleaned_at"] is None


def test_health_endpoint_includes_ai_cleanup_24h(fastapi_client) -> None:
    """``GET /news/health`` now carries the ``ai_cleanup_24h`` block."""
    resp = fastapi_client.get("/news/health")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "ai_cleanup_24h" in body
    block = body["ai_cleanup_24h"]
    assert set(block.keys()) == {
        "total",
        "cleaned",
        "skipped",
        "failed",
        "cleaned_pct",
        "alert_threshold_pct",
        "alert",
    }
    # Empty DB → all zeros, no alert.
    assert block["total"] == 0
    assert block["cleaned"] == 0
    assert block["skipped"] == 0
    assert block["failed"] == 0
    assert block["cleaned_pct"] == 0.0
    assert block["alert_threshold_pct"] == 70.0
    assert block["alert"] is False


# ---------------------------------------------------------------------------
# Tiered extraction (2026-07-21): local trafilatura → Jina → LLM fallback
# ---------------------------------------------------------------------------


def _article_html(title: str, paragraphs: list[str]) -> str:
    body = "".join(f"<p>{p}</p>" for p in paragraphs)
    return (
        "<html><head><title>t</title></head><body>"
        "<nav><a href='/'>首页</a><a href='/nav'>导航菜单</a></nav>"
        f"<article><h1>{title}</h1>{body}</article>"
        "<footer><p>相关阅读</p><p>免责声明</p></footer>"
        "</body></html>"
    )


def test_fetch_prefers_local_trafilatura(db_session) -> None:
    """When the local tier extracts a body, Jina is never called."""
    article = _seed_full_text_article(db_session)
    paras = [
        "本地抽取的第一段正文内容，写得足够长，用来确保 trafilatura 能把这部分识别为文章主体。"
        "再多补一句，保证段落饱满，抽取结果稳定可靠，不会因为太短而被判定为噪音。" * 2,
        "第二段正文同样包含足够多的内容，确保确定性清洗之后依然可以通过最小正文长度阈值的检查。"
        "同样再补充一句，让段落看起来更自然，也更接近真实的财经资讯正文。" * 2,
    ]
    html = _article_html(article.title, paras)

    with (
        patch.object(ContentFetcher, "_fetch_html", return_value=html),
        patch("app.services.news.content_fetcher.httpx.get") as mocked_get,
    ):
        result = ContentFetcher(db_session).fetch(article.id, force=True)

    assert result.success is True
    assert result.ai_cleanup_status == "cleaned"
    mocked_get.assert_not_called()  # Jina fallback never fired
    assert result.content is not None
    assert "第一段正文" in result.content
    assert "相关阅读" not in result.content
    assert "免责声明" not in result.content
    assert "导航菜单" not in result.content


def test_fetch_falls_back_to_jina_when_local_fails(db_session) -> None:
    """Trafilatura finds nothing → the Jina tier takes over."""
    article = _seed_full_text_article(db_session)
    fake_md = (
        "# jina body\n\n"
        "Jina 兜底拿到的正文内容，长度足够通过最小正文阈值检查，"
        "用于验证本地抽取失败时会回退到 Jina Reader 抓取。"
        "这里再补充一句更长的正文，确保确定性清洗之后依然稳定超过阈值。"
    )
    with (
        patch.object(ContentFetcher, "_fetch_html", return_value="<html></html>"),
        patch(
            "app.services.news.content_fetcher._extract_with_trafilatura",
            return_value=None,
        ),
        patch(
            "app.services.news.content_fetcher.httpx.get",
            return_value=_fake_response(fake_md),
        ) as mocked_get,
    ):
        result = ContentFetcher(db_session).fetch(article.id, force=True)

    assert result.success is True
    mocked_get.assert_called_once()
    assert "Jina 兜底拿到的正文" in (result.content or "")


def test_fetch_llm_fallback_when_deterministic_tiers_fail(db_session) -> None:
    """Both deterministic tiers fail → the LLM tier isolates the body."""
    article = _seed_full_text_article(db_session)
    llm_body = "这是 LLM 从原始网页中抽取出的正文内容。" * 10
    # 2026-08-01: tier-3 新增真页面门（可见文本 ≥1500 才送 LLM），
    # 这里的直连 HTML 必须是一页真文章页，不能再是 "<html>noise</html>"。
    paras = [
        "这是一段足够长的正文内容，用来模拟真实文章页面的可见文本，"
        "确保 tier-3 的真页面判定能够通过并把页面送进 LLM 提取层。" * 5
        for _ in range(6)
    ]
    real_html = _article_html(article.title, paras)

    with (
        patch.object(ContentFetcher, "_fetch_html", return_value=real_html),
        patch(
            "app.services.news.content_fetcher._extract_with_trafilatura",
            return_value=None,
        ),
        patch.object(
            ContentFetcher, "_call_jina", side_effect=_JinaError("jina down")
        ),
        patch(
            "app.services.news.content_fetcher._extract_with_llm",
            return_value=llm_body,
        ) as llm_mock,
    ):
        result = ContentFetcher(db_session).fetch(article.id, force=True)

    assert result.success is True
    llm_mock.assert_called_once()
    assert "LLM 从原始网页中抽取出" in (result.content or "")


def test_fetch_fails_when_all_tiers_fail(db_session) -> None:
    article = _seed_full_text_article(db_session)
    with (
        patch.object(ContentFetcher, "_fetch_html", return_value="<html>noise</html>"),
        patch(
            "app.services.news.content_fetcher._extract_with_trafilatura",
            return_value=None,
        ),
        patch.object(
            ContentFetcher, "_call_jina", side_effect=_JinaError("jina down")
        ),
        patch(
            "app.services.news.content_fetcher._extract_with_llm",
            return_value=None,
        ),
    ):
        result = ContentFetcher(db_session).fetch(article.id, force=True)

    assert result.success is False
    assert "jina down" in (result.error or "")


class _FakeProvider:
    """Minimal stand-in for ``LLMProvider`` used by the LLM tier tests."""

    def __init__(self, output: str, available: bool = True) -> None:
        self._output = output
        self.is_available = available

    def complete(self, prompt, system=None, max_tokens=1024, temperature=0.7):
        return self._output


def test_llm_extract_strips_think_tags_and_code_fences() -> None:
    page_text = "导航 广告 " + "正文句子。" * 200
    output = "```markdown\n<think>reasoning</think>\n" + "正文句子。" * 100 + "\n```"
    with patch(
        "app.services.llm.get_llm_provider",
        return_value=_FakeProvider(output),
    ):
        result = _extract_with_llm(page_text, "标题")
    assert result is not None
    assert "<think>" not in result
    assert not result.startswith("```")
    assert "正文句子" in result


def test_llm_extract_rejects_too_short_output() -> None:
    with patch(
        "app.services.llm.get_llm_provider",
        return_value=_FakeProvider("太短"),
    ):
        assert _extract_with_llm("很长的页面内容" * 500, "标题") is None


def test_llm_extract_skips_when_provider_unavailable() -> None:
    with patch(
        "app.services.llm.get_llm_provider",
        return_value=_FakeProvider("x" * 500, available=False),
    ):
        assert _extract_with_llm("页面内容" * 500, "标题") is None


def test_html_to_text_strips_scripts_and_tags() -> None:
    html = (
        "<html><head><style>.a{color:red}</style>"
        "<script>var tracker = 1;</script></head>"
        "<body><h1>标题</h1><p>正文段落</p><!-- comment --></body></html>"
    )
    text = _html_to_text(html)
    assert "正文段落" in text
    assert "tracker" not in text
    assert "color:red" not in text
    assert "<p>" not in text


def test_clean_strips_sina_style_trailing_promo() -> None:
    """Real-world residue seen on finance.sina.com.cn (2026-07-22): the
    editor-credit line and the VIP/APP/QR-code promo block must go."""
    from app.services.news.content_fetcher import _clean_jina_body

    raw = (
        "真正的正文第一段，内容足够长，确保清洗之后可以通过最小正文长度阈值检查。\n\n"
        "真正的正文第二段，同样写得足够长，保证整个清洗流程结束后仍然有正文剩下。\n\n"
        "责任编辑：李桐\n\n"
        "## VIP课程推荐\n\n"
        "## APP专享直播\n\n"
        "## 热门推荐\n\n"
        "*收起*\n\n"
        "24小时滚动播报最新的财经资讯和视频，更多粉丝福利扫描二维码关注（sinafinance）"
    )
    cleaned = _clean_jina_body(raw, "标题")
    assert "真正的正文第一段" in cleaned
    assert "真正的正文第二段" in cleaned
    for noise in ("责任编辑", "VIP课程", "APP专享", "热门推荐", "收起", "粉丝福利"):
        assert noise not in cleaned


# ---------------------------------------------------------------------------
# 2026-07-29: nav-junk cleanup + tier validation + flash confirmation
# ---------------------------------------------------------------------------


def test_strip_boilerplate_drops_link_only_lines() -> None:
    """NDTV Profit / jiemian EN leak their whole nav through Jina as
    bulleted link lists, social-button rows and empty anchors. All of
    these line shapes must be stripped."""
    from app.services.news.content_fetcher import _clean_jina_body

    nav_block = "\n".join([
        "[](https://example.com/article/1)",
        "[Get App](javascript:void(0))",
        "*   [Live TV](https://example.com/live-tv \"Live TV\")",
        "*   [Latest](https://example.com/latest \"Latest\")",
        "    *   [India](https://example.com/india)",
        "[facebook](https://fb.com/x)[twitter](https://x.com/y)[instagram](https://ig.com/z)",
        "[![Image 4: Add Us As Preferred](https://example.com/i.png)](https://example.com/pref)",
        "*   [Email](mailto:?subject=Hello)",
    ])
    body = (
        "Asian stock markets swung lower on Wednesday after an early "
        "advance lost momentum, with heavy selling in South Korea and "
        "Japan dragging regional sentiment lower through the session."
    )
    cleaned = _clean_jina_body(nav_block + "\n\n" + body, "Markets today")
    assert body in cleaned
    for noise in ("Live TV", "Latest", "facebook", "Get App", "mailto", "Image 4"):
        assert noise not in cleaned


def test_strip_boilerplate_keeps_body_sentence_containing_link() -> None:
    """A real body sentence that merely *contains* an inline link must
    survive — only lines made of nothing but links are nav."""
    from app.services.news.content_fetcher import _clean_jina_body

    body = (
        "According to [Tilleke & Gibbins](https://example.com/firm), the "
        "appeals court ordered the cancellation of the defendant's "
        "trademark registrations and awarded damages, a ruling lawyers "
        "described as the largest of its kind in the country."
    )
    cleaned = _clean_jina_body(body, "Title")
    assert "appeals court ordered" in cleaned


def test_strip_boilerplate_drops_english_promo_lines() -> None:
    """Standalone English boilerplate (Advertisement / Scan to Download /
    Read Time / Published On) is dropped; an in-body sentence starting
    with the same words is kept."""
    from app.services.news.content_fetcher import _clean_jina_body

    raw = "\n".join([
        "Advertisement",
        "Scan to Download",
        "Read Time: 2 mins",
        "Published On Jul 29, 2026 09:13 IST",
        "",
        "Advertisement revenue grew 20% year on year, the company said "
        "in its quarterly filing, beating analyst expectations for the "
        "third consecutive quarter.",
    ])
    cleaned = _clean_jina_body(raw, "Earnings")
    assert "Read Time" not in cleaned
    assert "Published On" not in cleaned
    assert "\nAdvertisement\n" not in f"\n{cleaned}\n"
    assert "Advertisement revenue grew 20%" in cleaned


def test_extraction_is_junk_detects_nav_dump() -> None:
    from app.services.news.content_fetcher import _extraction_is_junk

    nav = "\n".join(
        f"*   [Section {i}](https://example.com/s{i})" for i in range(12)
    )
    assert _extraction_is_junk(nav) is True
    assert _extraction_is_junk("") is True
    assert _extraction_is_junk("too short") is True
    real_body = (
        "真正的正文段落，包含足够长的内容，可以通过最小长度阈值检查，"
        "并且几乎没有链接字符，导航行占比也为零，所以不应被判为垃圾。"
        "再补充一句，让总长度稳定超过八十个字符的阈值。"
    )
    assert _extraction_is_junk(real_body) is False


def test_tier1_boilerplate_falls_through_to_jina(db_session) -> None:
    """Sina case (2026-07-29): trafilatura returns the sidebar promo
    block instead of the article. The gate must reject it and let the
    Jina tier deliver the real body."""
    article = _seed_full_text_article(db_session)
    sina_sidebar = (
        "## VIP课程推荐\n\n加载中...\n\n## APP专享直播\n\n## 热门推荐\n\n"
        "*收起*\n\n新浪财经公众号\n\n"
        "24小时滚动播报最新的财经资讯和视频，更多粉丝福利扫描二维码关注"
    )
    jina_body = (
        "# 多家机构上调可口可乐目标价\n\n"
        "多家投行在最新研报中上调了可口可乐的目标价，认为其二季度业绩"
        "展现了定价能力和成本控制的韧性，正文内容足够长，可以通过最小"
        "正文长度阈值的检查，确保被识别为真实正文而不是导航垃圾。"
    )
    with (
        patch.object(ContentFetcher, "_fetch_html", return_value="<html>page</html>"),
        patch(
            "app.services.news.content_fetcher._extract_with_trafilatura",
            return_value=sina_sidebar,
        ),
        patch(
            "app.services.news.content_fetcher.httpx.get",
            return_value=_fake_response(jina_body),
        ) as mocked_get,
    ):
        result = ContentFetcher(db_session).fetch(article.id, force=True)

    assert result.success is True
    assert result.ai_cleanup_status == "cleaned"
    mocked_get.assert_called_once()  # Jina tier was consulted
    assert "上调了可口可乐的目标价" in (result.content or "")
    assert "VIP课程" not in (result.content or "")


def test_thin_tier1_falls_through_and_flash_is_confirmed(db_session) -> None:
    """Jiemian flash (2026-07-29): both tiers return the same 30-char
    one-liner (the article genuinely IS a flash). It must be stored as
    full content with status ``cleaned`` instead of failing."""
    normalizer = NewsNormalizer(db_session)
    flash = "7月29日下午，长鑫科技成交额达300亿元，现涨6.6%。"
    raw = RawArticle(
        source="jiemian",
        url="https://www.jiemian.com/article/14843296.html",
        title="长鑫科技成交额达300亿元",
        published_at=datetime.now(tz=UTC),
        body=flash,
    )
    article = normalizer.normalize(raw)
    db_session.commit()
    assert article is not None and article.full_content is None

    jina_md = (
        "[![Image 1: logo](https://example.com/logo.svg)](https://example.com/)\n\n"
        "*   [首页](https://example.com/)\n\n"
        "*   [科技](https://example.com/tech)\n\n"
        f"{flash}\n"
    )
    with (
        patch.object(ContentFetcher, "_fetch_html", return_value="<html>page</html>"),
        patch(
            "app.services.news.content_fetcher._extract_with_trafilatura",
            return_value=flash,
        ),
        patch(
            "app.services.news.content_fetcher.httpx.get",
            return_value=_fake_response(jina_md),
        ),
    ):
        result = ContentFetcher(db_session).fetch(article.id, force=True)

    assert result.success is True
    assert result.ai_cleanup_status == "cleaned"
    assert result.content is not None and "长鑫科技成交额达300亿元" in result.content
    db_session.refresh(article)
    assert article.full_content is not None
    assert "长鑫科技成交额达300亿元" in article.full_content
    assert article.ai_cleanup_status == "cleaned"


def test_short_extraction_mismatching_body_still_fails(db_session) -> None:
    """A thin extraction that does NOT match the RSS body is a genuine
    extraction failure (the site has a longer article) — must stay
    ``failed`` and cache nothing."""
    normalizer = NewsNormalizer(db_session)
    raw = RawArticle(
        source="jiemian",
        url="https://www.jiemian.com/article/long-form.html",
        title="深度长文",
        published_at=datetime.now(tz=UTC),
        body="这是一篇深度长文的摘要，正文其实有两千字，页面抓取只拿到了一句无关的话。",
    )
    article = normalizer.normalize(raw)
    db_session.commit()

    with (
        patch.object(ContentFetcher, "_fetch_html", return_value="<html>page</html>"),
        patch(
            "app.services.news.content_fetcher._extract_with_trafilatura",
            return_value="本网站使用Cookie以提供更佳体验。",
        ),
        patch.object(
            ContentFetcher, "_call_jina", side_effect=_JinaError("jina down")
        ),
        patch(
            "app.services.news.content_fetcher._extract_with_llm",
            return_value=None,
        ),
    ):
        result = ContentFetcher(db_session).fetch(article.id, force=True)

    assert result.success is False
    assert result.ai_cleanup_status == "failed"
    db_session.refresh(article)
    assert article.full_content is None
    assert article.ai_cleanup_status == "failed"


def test_total_failure_records_failed_status(db_session) -> None:
    """2026-07-29: when every tier fails the attempt is now recorded
    (``ai_cleanup_status='failed'``) so ops can tell permanent failures
    apart from never-attempted rows. ``full_content`` stays NULL so the
    drain keeps retrying."""
    article = _seed_full_text_article(db_session)
    with (
        patch.object(ContentFetcher, "_fetch_html", return_value=None),
        patch.object(
            ContentFetcher, "_call_jina", side_effect=_JinaError("jina 403")
        ),
    ):
        result = ContentFetcher(db_session).fetch(article.id, force=True)

    assert result.success is False
    db_session.refresh(article)
    assert article.full_content is None
    assert article.full_content_fetched_at is None
    assert article.ai_cleanup_status == "failed"
    assert article.ai_cleaned_at is not None


def test_jina_nav_only_response_is_not_cached(db_session) -> None:
    """When Jina returns nothing but the site menu (no article text at
    all), the cleaned junk must be rejected instead of cached."""
    article = _seed_full_text_article(db_session)
    nav_only = "\n".join(
        ["# Site Menu", ""]
        + [f"*   [Section {i}](https://example.com/s{i})" for i in range(15)]
        + ["", "Advertisement"]
    )
    with patch(
        "app.services.news.content_fetcher.httpx.get",
        return_value=_fake_response(nav_only),
    ):
        result = ContentFetcher(db_session).fetch(article.id, force=True)

    assert result.success is False
    db_session.refresh(article)
    assert article.full_content is None
    assert article.ai_cleanup_status == "failed"


def test_jina_api_key_adds_authorization_header(db_session) -> None:
    """``settings.jina_api_key`` is forwarded as a Bearer token so
    abuse-blocked domains (investing.com) can be unlocked."""
    article = _seed_full_text_article(db_session)
    fake_settings = SimpleNamespace(jina_api_key="test-key-123")
    captured: dict = {}

    def _spy_get(url, **kwargs):
        captured.update(kwargs)
        return _fake_response(
            "# body\n\n"
            + "正文内容，长度足够通过最小正文长度阈值检查，清洗之后依然是完整的段落。" * 4
        )

    with (
        patch(
            "app.services.news.content_fetcher.get_settings",
            return_value=fake_settings,
        ),
        patch(
            "app.services.news.content_fetcher.httpx.get",
            side_effect=_spy_get,
        ),
    ):
        result = ContentFetcher(db_session).fetch(article.id, force=True)

    assert result.success is True
    headers = captured.get("headers") or {}
    assert headers.get("Authorization") == "Bearer test-key-123"


def test_normalizer_seeds_full_content_for_cls_flash(db_session) -> None:
    """2026-07-29: 财联社电报 API content IS the complete flash — seed
    ``full_content`` at ingestion so the SPA detail page is never
    re-fetched (and short flashes stop showing as missing content)."""
    normalizer = NewsNormalizer(db_session)
    raw = RawArticle(
        source="cls",
        url="https://www.cls.cn/detail/2439980",
        title="加拿大皇家银行下调波音目标价",
        published_at=datetime.now(tz=UTC),
        body="财联社7月29日电，加拿大皇家银行将波音目标价从275美元下调至265美元。",
    )
    article = normalizer.normalize(raw)
    db_session.commit()
    assert article is not None
    assert article.full_content == raw.body


def test_normalizer_still_refetches_sina_teaser(db_session) -> None:
    """Sina's ``intro`` is a teaser, not the full article — it must NOT
    be seeded as full content (regression guard for the allowlist)."""
    normalizer = NewsNormalizer(db_session)
    raw = RawArticle(
        source="sina_finance",
        url="https://finance.sina.com.cn/stock/x.shtml",
        title="某深度报道",
        published_at=datetime.now(tz=UTC),
        body="摘要：这是一篇深度报道的简介，正文远长于此。",
    )
    article = normalizer.normalize(raw)
    db_session.commit()
    assert article is not None
    assert article.full_content is None


def test_clean_strips_investing_style_page_chrome() -> None:
    """investing.com bodies arrive wrapped in page-header navigation
    (Popular Searches / Sign In / Financial News / byline stubs) and a
    comment + market-quote + disclaimer tail. The cleaner must keep
    only the real article body."""
    from app.services.news.content_fetcher import _clean_jina_body

    raw = "\n".join([
        "#### Popular Searches",
        "",
        "##### Please try another search",
        "",
        "*   Sign In",
        "*   Free Sign Up",
        "",
        "Financial News",
        "",
        "More In News",
        "",
        "Analysis",
        "",
        "Real Time Charts",
        "",
        "Author[Vlad Schepkov](https://www.investing.com/members/1)",
        "",
        "Published 07/29/2026, 12:41 PM",
        "",
        "© Reuters",
        "",
        "In this article:",
        "",
        "Investing.com -- Telecom Italia posted second-quarter core "
        "earnings on Wednesday that matched analyst expectations, with "
        "growth in its Brazilian unit and enterprise division.",
        "",
        "The company's EBITDA after leases reached €998 million, "
        "compared with analyst consensus of €995 million.",
        "",
        "## Latest comments",
        "",
        "51,928.60",
        "",
        "-818.9",
        "",
        "| Name | Last | Chg. % |",
        "",
        "Risk Disclosure: Trading in financial instruments involves risk.",
    ])
    cleaned = _clean_jina_body(raw, "Telecom Italia earnings")
    assert "Popular Searches" not in cleaned
    assert "Sign In" not in cleaned
    assert "Financial News" not in cleaned
    assert "Vlad Schepkov" not in cleaned
    assert "Published 07/29" not in cleaned
    assert "Latest comments" not in cleaned
    assert "51,928.60" not in cleaned
    assert "Risk Disclosure" not in cleaned
    assert "Telecom Italia posted second-quarter" in cleaned
    assert "EBITDA after leases reached" in cleaned


def test_article_endpoint_does_not_revive_failed_cache(fastapi_client, seeded_article, db_session):
    seeded_article.full_content = "Failed extraction placeholder"
    seeded_article.full_content_fetched_at = datetime.now(UTC)
    seeded_article.ai_cleanup_status = "failed"
    db_session.commit()
    with patch("app.services.news.content_fetcher.httpx.get") as outbound:
        resp = fastapi_client.post(f"/news/{seeded_article.id}/fetch-content")
    assert resp.status_code == 200 and not resp.json()["success"]
    assert "placeholder" not in resp.text
    outbound.assert_not_called()


def test_article_endpoint_rejects_uncommitted_result(fastapi_client, seeded_article):
    uncommitted = SimpleNamespace(success=True, cached=False, content="Uncommitted result")
    with patch("app.services.news.content_fetcher.ContentFetcher.fetch", return_value=uncommitted):
        resp = fastapi_client.post(f"/news/{seeded_article.id}/fetch-content")
    assert resp.status_code == 200 and not resp.json()["success"]
    assert "Uncommitted result" not in resp.text


def test_extraction_does_not_claim_persistence_after_rollback(db_session, seeded_article):
    md = "This public article supplies a long enough standalone paragraph for a local test. " * 3
    with (
        patch("app.services.news.content_fetcher.httpx.get", return_value=_fake_response(md)),
        patch.object(db_session, "commit", side_effect=RuntimeError("offline")),
    ):
        result = ContentFetcher(db_session).fetch(seeded_article.id, force=True)
    assert result.success
    assert not result.persisted


@pytest.mark.parametrize("long_form", [False, True])
def test_jiemian_dated_rankings_are_never_the_body(db_session, long_form):
    article = _seed_full_text_article(db_session)
    article.source = "jiemian"
    article.body = "一条与榜单无关的摘录。"
    article.full_content = None
    db_session.commit()
    body = "某项指标更新。" if not long_form else "这是一段经过整理的消息。" * 26
    markdown = body + "\n\n热门排行January 01\n\n" + "- 推荐列表中无关的其他新闻。\n" * 24
    raw = _jina_structured(article.title, "2026-07-11 15:59", markdown)
    with patch("app.services.news.content_fetcher.httpx.get", return_value=_fake_response(raw)):
        result = ContentFetcher(db_session).fetch(article.id, force=True)
    assert result.success == long_form
    assert "热门排行" not in (article.full_content or "")
    assert article.engagement["reading_check"]["result"] == ("page" if long_form else "ranking_tail")
