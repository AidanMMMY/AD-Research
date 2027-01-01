"""Tests for the news AI-translation service + /translate endpoint.

Covers:

* Service unit tests (no LLM call) — cache hit, language gate,
  empty-body guard, ``unsupported target_language`` rejection.
* Service unit tests with a stubbed LLM provider — first call
  persists, second call returns cached, no LLM call.
* API smoke tests — 200 on success, 400 on non-English, 404 on
  missing, 429 when the daily limit trips, 409 when the Redis
  lock is held.

The tests reuse the in-memory SQLite engine and ``FakeRedis``
fixture defined in this directory's ``conftest.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.database import Base
from app.services.news._model_loader import NewsArticle

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def news_db():
    """Fresh in-memory SQLite with only the news tables created.

    Mirrors the ``news_db`` fixture in ``test_news.py`` but kept local
    so this file can run standalone.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    engine = create_engine(
        "sqlite:///:memory:",
        echo=False,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)
        engine.dispose()


class _FakeUser:
    """Stand-in for ``UserResponse`` so the endpoint accepts us."""

    id = 1
    username = "tester"
    role = "user"


@pytest.fixture
def api_client(news_db, fake_redis, monkeypatch):
    """FastAPI TestClient with get_db + auth + redis_lock stubbed."""
    from app.api.v1 import news as news_module

    def _override_db():
        try:
            yield news_db
        finally:
            pass

    def _override_user():
        return _FakeUser()

    # The endpoint imports ``get_redis_client`` by name, so the
    # core-level patch in ``conftest.fake_redis`` isn't enough — also
    # patch the consumer's reference so both the rate-limit ``incr``
    # and the ``redis_lock`` use the fake instance.
    monkeypatch.setattr(news_module, "get_redis_client", lambda: fake_redis)

    test_app = FastAPI()
    test_app.include_router(news_module.router, prefix="/api/v1/news")
    test_app.dependency_overrides[news_module.get_db] = _override_db
    test_app.dependency_overrides[news_module.get_current_user] = _override_user
    with TestClient(test_app) as client:
        yield client
    test_app.dependency_overrides.clear()


def _make_english_article(
    news_db,
    *,
    body: str | None = "Hello world.",
    importance: int | None = 4,
    key: str = "1",
) -> NewsArticle:
    """Build a non-Chinese article; ``importance`` defaults to 4 (already
    categorized, above the 2026-08-25 body-translation gate) so existing
    tests keep exercising the body path — gate-specific tests pass an
    explicit value. ``key`` uniquifies url/url_hash for multi-row tests."""
    now = datetime.now(tz=UTC)
    a = NewsArticle(
        source="cnbc",
        source_id=f"t-{key}",
        url=f"https://example.com/a-{key}",
        url_hash=f"hash-{key}",
        title="An English article",
        summary="Short intro",
        body=body,
        language="en",
        market="us",
        published_at=now,
        importance=importance,
    )
    news_db.add(a)
    news_db.commit()
    news_db.refresh(a)
    return a


def _make_chinese_article(news_db) -> NewsArticle:
    now = datetime.now(tz=UTC)
    a = NewsArticle(
        source="xinhua_rss",
        source_id="t-zh",
        url="https://example.com/zh",
        url_hash="hash-zh",
        title="一篇中文文章",
        body="中文正文",
        language="zh",
        market="cn_a",
        published_at=now,
    )
    news_db.add(a)
    news_db.commit()
    news_db.refresh(a)
    return a


def _patch_provider(translation_text: str = "你好，世界。"):
    """Patch the ``get_llm_provider`` factory so no real network call is made.

    Returns a context manager; yields the mock instance so tests can
    inspect ``call_count`` or change behaviour mid-test.
    """
    fake_provider = MagicMock()
    fake_provider.is_available = True
    fake_provider.chat.return_value = translation_text
    return patch(
        "app.services.llm.get_llm_provider",
        return_value=fake_provider,
    ), fake_provider


# ---------------------------------------------------------------------------
# Service unit tests
# ---------------------------------------------------------------------------


class TestNewsTranslationService:
    def test_translate_persists_and_returns_translation(self, news_db):
        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db)
        ctx, fake_provider = _patch_provider("你好，世界。")
        with ctx:
            result = NewsTranslationService(news_db).translate(article.id)

        assert result["translation"] == "你好，世界。"
        assert result["cached"] is False
        assert result["source_language"] == "en"
        assert result["target_language"] == "zh"
        assert result["generated_at"] is not None
        # DB row should now be populated.
        news_db.refresh(article)
        assert article.translated_zh == "你好，世界。"
        assert article.translation_generated_at is not None
        # LLM called twice: once for the title (title_zh bonus fill,
        # 2026-07-26) and once for the body.
        assert fake_provider.chat.call_count == 2
        assert article.title_zh == "你好，世界。"

    def test_cache_hit_skips_llm(self, news_db):
        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db)
        ctx, fake_provider = _patch_provider("首次翻译")
        with ctx:
            first = NewsTranslationService(news_db).translate(article.id)
        assert first["cached"] is False

        # Second call — same row, different provider state to prove
        # the cache short-circuits before the LLM is invoked.
        ctx2, fake_provider2 = _patch_provider("不应该被调用")
        with ctx2:
            second = NewsTranslationService(news_db).translate(article.id)

        assert second["cached"] is True
        assert second["translation"] == "首次翻译"
        assert second["generated_at"] == first["generated_at"]
        assert fake_provider2.chat.call_count == 0

    def test_non_english_raises_value_error(self, news_db):
        from app.services.news.translation_service import NewsTranslationService

        article = _make_chinese_article(news_db)
        with pytest.raises(ValueError) as exc:
            NewsTranslationService(news_db).translate(article.id)
        assert "language" in str(exc.value).lower() or "English" in str(exc.value)

    def test_unknown_article_raises_value_error(self, news_db):
        from app.services.news.translation_service import NewsTranslationService

        with pytest.raises(ValueError) as exc:
            NewsTranslationService(news_db).translate(99999)
        assert "not found" in str(exc.value).lower()

    def test_empty_body_raises_value_error(self, news_db):
        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db, body=None)
        # Also blank out full_content on the row.
        article.full_content = None
        news_db.commit()

        with pytest.raises(ValueError) as exc:
            NewsTranslationService(news_db).translate(article.id)
        assert "no body" in str(exc.value).lower()

    def test_unsupported_target_language(self, news_db):
        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db)
        with pytest.raises(ValueError) as exc:
            NewsTranslationService(news_db).translate(
                article.id, target_language="es"
            )
        assert "Unsupported" in str(exc.value)

    def test_full_content_used_when_present(self, news_db):
        """Prefer Jina-fetched ``full_content`` over ``body``."""
        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db, body="short body")
        article.full_content = "Long full content here"
        news_db.commit()

        ctx, fake_provider = _patch_provider("完整正文")
        with ctx:
            result = NewsTranslationService(news_db).translate(article.id)

        assert result["translation"] == "完整正文"
        # Confirm the LLM was given the full_content text.
        kwargs = fake_provider.chat.call_args.kwargs
        messages = kwargs.get("messages") or []
        assert messages
        sent = messages[0]["content"]
        assert "Long full content here" in sent

    def test_provider_no_key_raises_runtime_error(self, news_db):
        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db)

        class _NoKeyProvider:
            is_available = False
            def chat(self, *a, **k):  # pragma: no cover
                return ""

        # When is_available is False, the service should raise RuntimeError.
        with patch(
            "app.services.llm.get_llm_provider",
            return_value=_NoKeyProvider(),
        ), pytest.raises(RuntimeError) as exc:
            NewsTranslationService(news_db).translate(article.id)
        assert "_NoKeyProvider" in str(exc.value)
        assert "not configured" in str(exc.value)

    def test_get_cached_translation(self, news_db):
        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db)
        # Initially None.
        assert (
            NewsTranslationService(news_db).get_cached_translation(article.id) is None
        )
        # Persist a value.
        article.translated_zh = "缓存"
        news_db.commit()
        assert (
            NewsTranslationService(news_db).get_cached_translation(article.id)
            == "缓存"
        )


# ---------------------------------------------------------------------------
# API smoke tests
# ---------------------------------------------------------------------------


class TestTranslateEndpoint:
    def test_post_translate_returns_translation(self, api_client, news_db):
        article = _make_english_article(news_db)
        ctx, _ = _patch_provider("你好，世界。")
        with ctx:
            resp = api_client.post(f"/api/v1/news/{article.id}/translate")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["translation"] == "你好，世界。"
        assert body["cached"] is False
        assert body["target_language"] == "zh"

    def test_post_translate_caches_on_second_call(self, api_client, news_db):
        article = _make_english_article(news_db)
        ctx, fake_provider = _patch_provider("翻译 A")
        with ctx:
            first = api_client.post(f"/api/v1/news/{article.id}/translate")
        assert first.status_code == 200
        assert first.json()["cached"] is False
        # Title + body = two LLM calls on the first (uncached) request.
        assert fake_provider.chat.call_count == 2

        ctx2, fake_provider2 = _patch_provider("翻译 B（不应被调用）")
        with ctx2:
            second = api_client.post(f"/api/v1/news/{article.id}/translate")
        assert second.status_code == 200
        assert second.json()["cached"] is True
        assert second.json()["translation"] == "翻译 A"
        assert fake_provider2.chat.call_count == 0

    def test_non_english_returns_400(self, api_client, news_db):
        article = _make_chinese_article(news_db)
        resp = api_client.post(f"/api/v1/news/{article.id}/translate")
        assert resp.status_code == 400
        assert "language" in resp.json()["detail"].lower()

    def test_missing_article_returns_404(self, api_client, news_db):
        resp = api_client.post("/api/v1/news/999999/translate")
        assert resp.status_code == 404

    def test_unsupported_target_language_returns_400(self, api_client, news_db):
        article = _make_english_article(news_db)
        resp = api_client.post(
            f"/api/v1/news/{article.id}/translate",
            params={"target_language": "es"},
        )
        assert resp.status_code == 400
        assert "Unsupported" in resp.json()["detail"]

    def test_daily_limit_returns_429(self, api_client, news_db, monkeypatch):
        from app.config import get_settings

        # Shrink the daily cap to 1 so the second call trips the limit.
        original = get_settings().news_translate_daily_limit
        get_settings().news_translate_daily_limit = 1
        try:
            article = _make_english_article(news_db)
            ctx, _ = _patch_provider("好的")
            with ctx:
                first = api_client.post(f"/api/v1/news/{article.id}/translate")
            assert first.status_code == 200

            # A current cache hit is read-only. A different article still
            # cannot initiate another generation after this user's cap.
            other = _make_english_article(news_db, key="other")
            ctx2, provider = _patch_provider("不再调用")
            with ctx2:
                cached = api_client.post(f"/api/v1/news/{article.id}/translate")
                second = api_client.post(f"/api/v1/news/{other.id}/translate")
            assert second.status_code == 429
            assert "上限" in second.json()["detail"]
            assert cached.status_code == 200 and cached.json()["cached"]
            provider.chat.assert_not_called()
        finally:
            get_settings().news_translate_daily_limit = original

    def test_provider_no_key_returns_502(self, api_client, news_db):
        article = _make_english_article(news_db)

        class _NoKeyProvider:
            is_available = False
            def chat(self, *a, **k):  # pragma: no cover
                return ""

        with patch(
            "app.services.llm.get_llm_provider",
            return_value=_NoKeyProvider(),
        ):
            resp = api_client.post(f"/api/v1/news/{article.id}/translate")
        assert resp.status_code == 502
        assert "_NoKeyProvider" in resp.json()["detail"]

    def test_get_article_includes_translation_fields(self, api_client, news_db):
        article = _make_english_article(news_db)
        article.translated_zh = "示例译文"
        article.translation_generated_at = datetime.now(tz=UTC)
        news_db.commit()

        resp = api_client.get(f"/api/v1/news/{article.id}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["translated_zh"] == "示例译文"
        assert body["translation_generated_at"] is not None

# ---------------------------------------------------------------------------
# Auto-translation pipeline (2026-07-26, ingestion-time title + body)
# ---------------------------------------------------------------------------


class TestAutoTranslate:
    """``NewsTranslationService.auto_translate`` — the ingestion-time path.

    Unlike ``translate()`` it must never raise (it runs inside the
    crawler write path), and it fills both ``title_zh`` and
    ``translated_zh`` for any non-Chinese article.
    """

    def test_fills_title_and_body(self, news_db):
        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db)
        ctx, fake_provider = _patch_provider("中文文本")
        with ctx:
            result = NewsTranslationService(news_db).auto_translate(article.id)

        assert result["skipped"] is False
        assert result["translated"] is True
        news_db.refresh(article)
        assert article.title_zh == "中文文本"
        assert article.translated_zh == "中文文本"
        # Two LLM calls: title + body.
        assert fake_provider.chat.call_count == 2

    def test_skips_chinese_without_llm(self, news_db):
        from app.services.news.translation_service import NewsTranslationService

        article = _make_chinese_article(news_db)
        ctx, fake_provider = _patch_provider()
        with ctx:
            result = NewsTranslationService(news_db).auto_translate(article.id)

        assert result["skipped"] is True
        assert result["reason"] == "chinese"
        assert fake_provider.chat.call_count == 0

    def test_missing_article_returns_skipped(self, news_db):
        from app.services.news.translation_service import NewsTranslationService

        result = NewsTranslationService(news_db).auto_translate(999999)
        assert result == {"article_id": 999999, "skipped": True, "reason": "not_found"}

    def test_llm_failure_leaves_row_untouched(self, news_db):
        """A provider exception must not propagate or write partial state."""
        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db)
        ctx, fake_provider = _patch_provider()
        fake_provider.chat.side_effect = RuntimeError("boom")
        with ctx:
            result = NewsTranslationService(news_db).auto_translate(article.id)

        news_db.refresh(article)
        assert article.title_zh is None
        assert article.translated_zh is None
        assert result["translated"] is False

    def test_title_cached_when_body_missing(self, news_db):
        """Title translation still lands when the article has no body text."""
        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db, body=None)
        article.summary = None
        news_db.commit()
        ctx, fake_provider = _patch_provider("仅标题")
        with ctx:
            result = NewsTranslationService(news_db).auto_translate(article.id)

        news_db.refresh(article)
        assert article.title_zh == "仅标题"
        assert article.translated_zh is None
        assert result["title_zh"] == "仅标题"
        # Body skipped (no source text) → only the title call happened.
        assert fake_provider.chat.call_count == 1

    def test_think_tags_stripped_before_persist(self, news_db):
        """MiniMax/DeepSeek leak <think> blocks; they must never reach the DB."""
        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db)
        ctx, fake_provider = _patch_provider(
            "<think>reasoning about the translation…</think>中文译文"
        )
        with ctx:
            result = NewsTranslationService(news_db).auto_translate(article.id)

        news_db.refresh(article)
        assert article.title_zh == "中文译文"
        assert article.translated_zh == "中文译文"
        assert "<think>" not in (article.title_zh or "")
        assert result["translated"] is True

    def test_think_only_response_treated_as_failure(self, news_db):
        """A response that is only a think block must not be persisted."""
        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db)
        ctx, fake_provider = _patch_provider("<think>only reasoning, no output</think>")
        with ctx:
            result = NewsTranslationService(news_db).auto_translate(article.id)

        news_db.refresh(article)
        assert article.title_zh is None
        assert article.translated_zh is None
        assert result["translated"] is False

    def test_stale_excerpt_translation_is_redone(self, news_db):
        """Full body arriving AFTER an excerpt translation must retrigger.

        Regression test for 2026-07-27: ingest-time translation ran on
        the RSS excerpt; when the full-content drain later filled
        ``full_content``, the reader was stuck with a translated teaser.
        """
        from datetime import timedelta

        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db)
        article.title_zh = "已有标题"
        article.translated_zh = "摘要的旧译文"
        article.translation_generated_at = datetime.now(tz=UTC).replace(tzinfo=None)
        # Full body lands 10 minutes AFTER the excerpt translation.
        article.full_content = "The complete full body of the article."
        article.full_content_fetched_at = (
            article.translation_generated_at + timedelta(minutes=10)
        )
        news_db.commit()

        ctx, fake_provider = _patch_provider("全文的新译文")
        with ctx:
            result = NewsTranslationService(news_db).auto_translate(article.id)

        news_db.refresh(article)
        assert article.translated_zh == "全文的新译文"
        assert result["translated"] is True
        assert result["cached"] is False
        # Body re-translated (title cached) → exactly one LLM call.
        assert fake_provider.chat.call_count == 1

    def test_fresh_translation_not_redone(self, news_db):
        """A translation made AFTER the full body arrived is kept."""
        from datetime import timedelta

        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db)
        article.title_zh = "已有标题"
        article.full_content = "Full body."
        article.full_content_fetched_at = datetime.now(tz=UTC).replace(tzinfo=None)
        article.translated_zh = "新鲜译文"
        article.translation_generated_at = (
            article.full_content_fetched_at + timedelta(minutes=1)
        )
        news_db.commit()

        ctx, fake_provider = _patch_provider("不应被调用")
        with ctx:
            result = NewsTranslationService(news_db).auto_translate(article.id)

        news_db.refresh(article)
        assert article.translated_zh == "新鲜译文"
        assert result["cached"] is True
        assert fake_provider.chat.call_count == 0


class TestAutoTranslateForIds:
    """``scheduler_translate_news.auto_translate_for_ids`` — the concurrent
    batch helper shared by the ingest path and the 10-minute drain job
    (reworked 2026-07-29 to fan out over worker threads)."""

    def test_aggregates_worker_stats(self, monkeypatch):
        from app.config import get_settings
        from app.services.news import scheduler_translate_news as mod

        outcomes = {
            1: {"article_id": 1, "skipped": False, "translated": True},
            2: {"article_id": 2, "skipped": True, "reason": "chinese"},
            3: {"article_id": 3, "skipped": False, "title_zh": "标题", "title_new": True, "translated": False},
        }
        monkeypatch.setattr(mod, "_translate_one", lambda aid: outcomes[aid])
        get_settings.cache_clear()
        try:
            stats = mod.auto_translate_for_ids([1, 2, 3], time_budget_sec=60)
        finally:
            get_settings.cache_clear()
        assert stats == {
            "attempted": 3,
            "translated": 2,
            "skipped": 1,
            "budget_exhausted": 0,
        }

    def test_budget_exhaustion_leaves_remainder(self, monkeypatch):
        from app.config import get_settings
        from app.services.news import scheduler_translate_news as mod

        monkeypatch.setattr(
            mod,
            "_translate_one",
            lambda aid: {"article_id": aid, "skipped": False, "translated": True},
        )
        # Swap the module's ``time`` reference (NOT the global time
        # module — ThreadPoolExecutor internals need the real one).
        # Tick 1: ``started``; ticks 2-3: in-budget checks (submit 2
        # tasks); tick 4 onwards: way past budget so submission stops.
        ticks = iter([0.0, 0.0, 0.0] + [10_000.0] * 10)
        monkeypatch.setattr(
            mod, "time", SimpleNamespace(monotonic=lambda: next(ticks))
        )
        get_settings.cache_clear()
        try:
            stats = mod.auto_translate_for_ids([1, 2, 3, 4, 5], time_budget_sec=1)
        finally:
            get_settings.cache_clear()
        assert stats["attempted"] == 2
        assert stats["budget_exhausted"] == 3

    def test_worker_exception_does_not_break_batch(self, monkeypatch):
        from app.config import get_settings
        from app.services.news import scheduler_translate_news as mod

        def _boom(aid):
            raise RuntimeError("db down")

        monkeypatch.setattr(mod, "_translate_one", _boom)
        get_settings.cache_clear()
        try:
            stats = mod.auto_translate_for_ids([1, 2], time_budget_sec=60)
        finally:
            get_settings.cache_clear()
        assert stats["attempted"] == 2
        assert stats["translated"] == 0

    def test_empty_and_disabled_short_circuit(self, monkeypatch):
        from app.config import get_settings
        from app.services.news import scheduler_translate_news as mod

        assert mod.auto_translate_for_ids([]) == {
            "attempted": 0,
            "translated": 0,
            "skipped": 0,
            "budget_exhausted": 0,
        }
        get_settings.cache_clear()
        settings = get_settings()
        original = settings.news_translation_on_ingest
        settings.news_translation_on_ingest = False
        try:
            stats = mod.auto_translate_for_ids([1, 2, 3])
        finally:
            settings.news_translation_on_ingest = original
            get_settings.cache_clear()
        assert stats["attempted"] == 0


# ---------------------------------------------------------------------------
# Poison-queue guards (2026-07-31): no-text rows + retry cap + sensitive 422
# ---------------------------------------------------------------------------


class TestPendingTranslationSelection:
    """``_pending_translation_ids`` must not select rows that can never
    be translated — otherwise they occupy the newest-first batch window
    forever and starve the real backlog (2026-07-31 incident: ~200
    excerpt-only ``investing``/``seekingalpha`` rows froze the drain for
    days while etl_log reported ``written=200`` per tick)."""

    def test_no_text_row_with_cached_title_excluded(self, news_db):
        from app.services.news.scheduler_translate_news import (
            _pending_translation_ids,
        )

        article = _make_english_article(news_db, body=None)
        article.full_content = None
        article.title_zh = "标题已翻译"  # title done, body impossible
        news_db.commit()

        assert _pending_translation_ids(news_db, 100) == []

    def test_no_text_row_missing_title_kept(self, news_db):
        """Title translation only needs ``title`` — keep the row."""
        from app.services.news.scheduler_translate_news import (
            _pending_translation_ids,
        )

        article = _make_english_article(news_db, body=None)
        article.full_content = None
        news_db.commit()

        assert _pending_translation_ids(news_db, 100) == [article.id]

    def test_row_with_body_kept(self, news_db):
        from app.services.news.scheduler_translate_news import (
            _pending_translation_ids,
        )

        article = _make_english_article(news_db, body="Some real body text.")
        news_db.commit()

        assert _pending_translation_ids(news_db, 100) == [article.id]

    def test_row_at_retry_cap_excluded(self, news_db):
        from app.services.news.scheduler_translate_news import (
            _pending_translation_ids,
        )
        from app.services.news.translation_service import _MAX_TRANSLATION_ATTEMPTS

        article = _make_english_article(news_db)
        article.translation_attempts = _MAX_TRANSLATION_ATTEMPTS
        news_db.commit()

        assert _pending_translation_ids(news_db, 100) == []

    def test_row_below_retry_cap_kept(self, news_db):
        from app.services.news.scheduler_translate_news import (
            _pending_translation_ids,
        )
        from app.services.news.translation_service import _MAX_TRANSLATION_ATTEMPTS

        article = _make_english_article(news_db)
        article.translation_attempts = _MAX_TRANSLATION_ATTEMPTS - 1
        news_db.commit()

        assert _pending_translation_ids(news_db, 100) == [article.id]


class TestTranslationAttemptBookkeeping:
    """``auto_translate`` increments ``translation_attempts`` on failure,
    resets it on success, and jumps straight to the cap for
    deterministic sensitive-content rejections."""

    def test_generic_failure_increments_attempts(self, news_db):
        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db)
        ctx, fake_provider = _patch_provider()
        fake_provider.chat.side_effect = RuntimeError("boom")
        with ctx:
            for _ in range(2):
                NewsTranslationService(news_db).auto_translate(article.id)

        news_db.refresh(article)
        assert article.translation_attempts == 2
        assert article.title_zh is None
        assert article.translated_zh is None

    def test_success_resets_attempts(self, news_db):
        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db)
        article.translation_attempts = 3
        news_db.commit()

        ctx, _ = _patch_provider("译文")
        with ctx:
            NewsTranslationService(news_db).auto_translate(article.id)

        news_db.refresh(article)
        assert article.translation_attempts == 0

    def test_sensitive_error_marks_permanently_skipped(self, news_db):
        from app.services.news.translation_service import (
            _MAX_TRANSLATION_ATTEMPTS,
            NewsTranslationService,
        )

        article = _make_english_article(news_db)
        ctx, fake_provider = _patch_provider()
        fake_provider.chat.side_effect = RuntimeError(
            "Error code: 422 - {'message': 'output new_sensitive (1027)'}"
        )
        with ctx:
            NewsTranslationService(news_db).auto_translate(article.id)

        news_db.refresh(article)
        assert article.translation_attempts == _MAX_TRANSLATION_ATTEMPTS
        assert article.title_zh is None

    def test_nothing_to_do_rows_report_skipped(self, news_db):
        """Cached title + no body text must NOT count as a fresh
        translation — the inflated ``written=200`` hid the 2026-07-31
        drain stall for days."""
        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db, body=None)
        article.full_content = None
        article.title_zh = "已有标题"
        news_db.commit()

        ctx, fake_provider = _patch_provider("不应被调用")
        with ctx:
            result = NewsTranslationService(news_db).auto_translate(article.id)

        assert result["skipped"] is True
        assert result["reason"] == "nothing_to_do"
        assert result["translated"] is False
        assert result["title_new"] is False
        assert fake_provider.chat.call_count == 0

    def test_new_title_sets_title_new_flag(self, news_db):
        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db, body=None)
        article.full_content = None
        news_db.commit()

        ctx, _ = _patch_provider("仅标题")
        with ctx:
            result = NewsTranslationService(news_db).auto_translate(article.id)

        assert result["title_new"] is True
        assert result["translated"] is False


class TestSensitiveErrorClassification:
    """``_call_llm_with_retry`` raises ``TranslationSensitiveError`` for
    MiniMax 422 sensitive-content rejections instead of returning None."""

    def test_sensitive_raises_dedicated_error(self, news_db):
        from app.services.news.translation_service import (
            NewsTranslationService,
            TranslationSensitiveError,
        )

        provider = MagicMock()
        provider.is_available = True
        provider.chat.side_effect = RuntimeError(
            "Error code: 422 - {'message': 'input new_sensitive (1026)'}"
        )
        service = NewsTranslationService(news_db)
        with pytest.raises(TranslationSensitiveError):
            service._call_llm_with_retry(provider, "sys", "user text")
        # No retry on a deterministic rejection.
        assert provider.chat.call_count == 1

    def test_429_still_retries_once_then_returns_none(self, news_db):
        from app.services.news.translation_service import NewsTranslationService

        provider = MagicMock()
        provider.is_available = True
        provider.chat.side_effect = RuntimeError("Error code: 429 - rate limit")
        service = NewsTranslationService(news_db)
        with patch("app.services.news.translation_service.time.sleep"):
            content, tokens = service._call_llm_with_retry(provider, "sys", "user")
        assert content is None
        assert provider.chat.call_count == 2


# ---------------------------------------------------------------------------
# Importance gate for BODY translation (2026-08-25 token-plan 治理)
# ---------------------------------------------------------------------------


class TestBodyTranslationImportanceGate:
    """``auto_translate`` gates the expensive body call on
    ``news_translation_body_min_importance`` (default 3); the cheap title
    call is never gated. Gated rows are NOT failures — no attempts
    increment, no partial state."""

    def test_below_gate_translates_title_only(self, news_db):
        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db, importance=2)
        ctx, fake_provider = _patch_provider("中文标题")
        with ctx:
            result = NewsTranslationService(news_db).auto_translate(article.id)

        news_db.refresh(article)
        assert article.title_zh == "中文标题"
        assert article.translated_zh is None
        assert result["title_new"] is True
        assert result["translated"] is False
        # Exactly one LLM call (title) — the body call was gated out.
        assert fake_provider.chat.call_count == 1

    def test_below_gate_with_cached_title_reports_gate_reason(self, news_db):
        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db, importance=1)
        article.title_zh = "已有标题"
        news_db.commit()

        ctx, fake_provider = _patch_provider("不应被调用")
        with ctx:
            result = NewsTranslationService(news_db).auto_translate(article.id)

        assert result["skipped"] is True
        assert result["reason"] == "below_importance_gate"
        assert fake_provider.chat.call_count == 0

    def test_uncategorized_row_waits_for_importance(self, news_db):
        """importance NULL (categorizer hasn't reached the row) = body
        gated for now; the drain picks the body up once categorization
        lands >= gate."""
        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db, importance=None)
        ctx, fake_provider = _patch_provider("中文标题")
        with ctx:
            result = NewsTranslationService(news_db).auto_translate(article.id)

        news_db.refresh(article)
        assert article.title_zh == "中文标题"
        assert article.translated_zh is None
        assert fake_provider.chat.call_count == 1

    def test_at_gate_translates_body(self, news_db):
        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db, importance=3)
        ctx, fake_provider = _patch_provider("中文文本")
        with ctx:
            result = NewsTranslationService(news_db).auto_translate(article.id)

        assert result["translated"] is True
        assert fake_provider.chat.call_count == 2

    def test_gate_value_is_config_driven(self, news_db, monkeypatch):
        """Raising the gate via settings must take effect without a
        code change (the lever for further token savings)."""
        from app.config import get_settings
        from app.services.news.translation_service import NewsTranslationService

        monkeypatch.setattr(
            get_settings(), "news_translation_body_min_importance", 5
        )
        article = _make_english_article(news_db, importance=4)
        article.title_zh = "已有标题"
        news_db.commit()

        ctx, fake_provider = _patch_provider("不应被调用")
        with ctx:
            result = NewsTranslationService(news_db).auto_translate(article.id)

        assert result["reason"] == "below_importance_gate"
        assert fake_provider.chat.call_count == 0

    def test_gated_body_does_not_increment_attempts(self, news_db):
        """A gate skip is not a failure — the row must not march toward
        the retry cap (it would never re-enter after categorization)."""
        from app.services.news.translation_service import NewsTranslationService

        article = _make_english_article(news_db, importance=2)
        article.title_zh = "已有标题"
        article.translation_attempts = 0
        news_db.commit()

        ctx, _ = _patch_provider()
        with ctx:
            NewsTranslationService(news_db).auto_translate(article.id)

        news_db.refresh(article)
        assert article.translation_attempts == 0


class TestPendingTranslationImportanceGate:
    """``_pending_translation_ids``: body branches require the importance
    gate; the title branch does not. Exclusion happens at the WHERE
    layer so gated rows never occupy the newest-first window."""

    def test_below_gate_body_only_row_excluded(self, news_db):
        from app.services.news.scheduler_translate_news import (
            _pending_translation_ids,
        )

        article = _make_english_article(news_db, importance=2)
        article.title_zh = "标题已翻译"
        news_db.commit()

        assert _pending_translation_ids(news_db, 100) == []

    def test_below_gate_missing_title_kept(self, news_db):
        """Title translation is cheap and ungated — the row stays
        eligible for its headline even below the body gate."""
        from app.services.news.scheduler_translate_news import (
            _pending_translation_ids,
        )

        article = _make_english_article(news_db, importance=2)
        news_db.commit()

        assert _pending_translation_ids(news_db, 100) == [article.id]

    def test_uncategorized_body_only_row_excluded(self, news_db):
        from app.services.news.scheduler_translate_news import (
            _pending_translation_ids,
        )

        article = _make_english_article(news_db, importance=None)
        article.title_zh = "标题已翻译"
        news_db.commit()

        assert _pending_translation_ids(news_db, 100) == []

    def test_at_gate_body_row_kept(self, news_db):
        from app.services.news.scheduler_translate_news import (
            _pending_translation_ids,
        )

        article = _make_english_article(news_db, importance=3)
        article.title_zh = "标题已翻译"
        news_db.commit()

        assert _pending_translation_ids(news_db, 100) == [article.id]

    def test_stale_retranslation_gated_too(self, news_db):
        """The expensive stale-retranslation branch respects the gate."""
        from datetime import timedelta

        from app.services.news.scheduler_translate_news import (
            _pending_translation_ids,
        )

        article = _make_english_article(news_db, importance=2)
        article.title_zh = "已有标题"
        article.translated_zh = "摘要的旧译文"
        article.translation_generated_at = datetime.now(tz=UTC).replace(tzinfo=None)
        article.full_content = "The complete full body."
        article.full_content_fetched_at = (
            article.translation_generated_at + timedelta(minutes=10)
        )
        news_db.commit()

        assert _pending_translation_ids(news_db, 100) == []


def _stale_article(db):
    row = _make_english_article(db)
    now = datetime.now(UTC).replace(tzinfo=None)
    row.title_zh = "示例标题"
    row.translated_zh = "早期摘要"
    row.translation_generated_at = now - timedelta(hours=2)
    row.full_content = "The entire article."
    row.full_content_fetched_at = now - timedelta(hours=1)
    db.commit()
    return row


def test_manual_update_reads_new_text_once_and_returns_explicit_utc(news_db, api_client):
    row = _stale_article(news_db)
    path = f"/api/v1/news/{row.id}"
    ctx, provider = _patch_provider("完整报道。")
    with ctx:
        first = api_client.post(path + "/translate")
        cached = api_client.post(path + "/translate")
        article = api_client.get(path)
    assert first.status_code == cached.status_code == article.status_code == 200
    assert first.json()["cached"] is False and cached.json()["cached"] is True
    provider.chat.assert_called_once()
    assert provider.chat.call_args.kwargs["messages"][0]["content"] == "The entire article."
    assert article.json()["translated_zh"] == "完整报道。"
    for result in (first, cached):
        when = datetime.fromisoformat(result.json()["generated_at"])
        assert when.tzinfo == UTC
        assert when > datetime.fromisoformat(article.json()["full_content_fetched_at"])


def test_manual_update_failure_keeps_old_translation(news_db, api_client):
    row = _stale_article(news_db)
    before = row.translation_generated_at
    ctx, _ = _patch_provider("<think>reasoning only</think>")
    with ctx:
        failed = api_client.post(f"/api/v1/news/{row.id}/translate")
    assert failed.status_code == 502
    news_db.refresh(row)
    assert row.translated_zh == "早期摘要" and row.translation_generated_at == before


@pytest.mark.parametrize("change", ["body", "translation", "source"])
def test_changed_material_during_manual_request_is_not_overwritten(news_db, api_client, change):
    from app.services.news.world_feeds import LINK_ONLY_SOURCES

    row = _make_english_article(news_db)
    row.title_zh = "示例标题"
    news_db.commit()
    ctx, provider = _patch_provider()

    def change_material(**_):
        if change == "body":
            row.full_content = "Corrected report"
        elif change == "source":
            row.source = next(iter(LINK_ONLY_SOURCES))
        else:
            row.translated_zh = "更新稿"
        news_db.commit()
        return "旧的翻译"

    provider.chat.side_effect = change_material
    with ctx:
        result = api_client.post(f"/api/v1/news/{row.id}/translate")
    assert result.status_code == 409
    assert "旧的翻译" not in result.text
    news_db.refresh(row)
    assert row.translated_zh == ("更新稿" if change == "translation" else None)


def test_manual_excerpt_excludes_failed_cleanup_text(news_db, api_client):
    row = _make_english_article(news_db, body=None)
    row.title_zh = "示例标题"
    row.full_content = "Failed marker only"
    row.ai_cleanup_status = "failed"
    news_db.commit()
    ctx, provider = _patch_provider("来源摘录")
    with ctx:
        result = api_client.post(f"/api/v1/news/{row.id}/translate")
    assert result.status_code == 200
    assert provider.chat.call_args.kwargs["messages"][0]["content"] == "Short intro"


def test_uncached_long_translation_discloses_limit_and_keeps_original(news_db, api_client):
    from app.services.news.translation_service import _MAX_INPUT_CHARS

    row = _make_english_article(news_db, body="Paragraph. " * 1700 + "End of article.")
    row.title_zh = "标题"
    news_db.commit()
    ctx, provider = _patch_provider("翻译内容")
    with ctx:
        result = api_client.post(f"/api/v1/news/{row.id}/translate")
        cached = api_client.post(f"/api/v1/news/{row.id}/translate")
    assert result.status_code == cached.status_code == 200
    assert "仅翻译前段" in result.json()["translation"] == cached.json()["translation"]
    provider.chat.assert_called_once()
    assert len(provider.chat.call_args.kwargs["messages"][0]["content"]) <= _MAX_INPUT_CHARS
    news_db.refresh(row)
    assert row.body.endswith("End of article.")


def test_manual_update_only_in_authorized_personal_workflow(api_client, news_db, monkeypatch):
    from app.services.llm import trial

    row = _stale_article(news_db)
    row.language = "ko"
    news_db.commit()
    path = f"/api/v1/news/{row.id}/translate"
    monkeypatch.setattr(trial, "workflows", lambda: True)
    monkeypatch.setenv("M3_TRIAL_USER_ID", "2")
    with patch("app.services.llm.minimax_provider.MiniMaxProvider") as provider:
        assert api_client.post(path).status_code == 503
        provider.assert_not_called()
        monkeypatch.setenv("M3_TRIAL_USER_ID", "1")
        provider.return_value.is_available = True
        provider.return_value.chat.return_value = "更新后的报道"
        assert api_client.post(path).json()["translation"] == "更新后的报道"
        assert api_client.post(path).json()["cached"] is True
        provider.assert_called_once_with(translation_language="ko")
        provider.return_value.chat.assert_called_once()
        monkeypatch.setenv("M3_TRIAL_USER_ID", "2")
        assert api_client.post(path).status_code == 503


def test_restricted_input_hidden_on_detail_and_held_before_charging(
    api_client, news_db, fake_redis, monkeypatch
):
    from app.services.llm import trial
    monkeypatch.setattr(trial, "enabled", lambda: False)
    article = _make_english_article(news_db)
    article.body_html = "<저작권자(c) 연합뉴스, 무단 전재-재배포, AI 학습 및 활용 금지>"
    news_db.commit()
    url = f"/api/v1/news/{article.id}"
    detail = api_client.get(url).json()
    assert detail["translation_restricted"] and not detail["can_translate"]
    assert "body_html" not in detail
    response = api_client.post(url + "/translate")
    assert response.status_code == 409 and "来源声明" in response.json()["detail"]
    assert not list(fake_redis.scan_iter(match="news_translate_user:*"))
