import os
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.api.v1 import research
from app.services.llm import get_llm_provider, trial
from app.services.news import scheduler_translate_news
from app.services.news.sentiment import scheduler_sentiment

OWNER = SimpleNamespace(id=73, role="user")
OTHER = SimpleNamespace(id=74, role="admin")


@pytest.fixture
def gate(monkeypatch):
    monkeypatch.setenv("M3_TRIAL_USER_ID", str(OWNER.id))
    monkeypatch.delenv("M3_WORKFLOWS_ENABLED", raising=False)
    for key in tuple(os.environ):
        if key.startswith("MINIMAX_SUBSCRIPTION_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("LLM_PROVIDER", "glm")
    monkeypatch.setenv("LLM_PROVIDER_CHAIN", "glm")
    monkeypatch.setenv("MINIMAX_CN_API_KEY", "test-only")
    monkeypatch.setattr(trial, "PREFIX", "test:m3:" + uuid4().hex + ":")
    monkeypatch.setattr(trial, "_fetch", lambda: {"five_pct": 0, "week_pct": 0, "at": 1})
    r = trial.get_redis_client()
    yield r
    for name in (
        "pause",
        "attempts",
        "optional",
        "recover",
        "failures",
        "samples",
        "quota",
        "events",
        "outputs",
        "rating_ticks",
        "blocked",
        "read",
    ):
        r.delete(trial.PREFIX + name)


def test_only_selected_identity_no_background_or_alternate(gate):
    assert not get_llm_provider().is_available
    assert research.get_ai_status(OTHER).state == "restricted"
    assert research.get_ai_status(OWNER).model == "MiniMax-M3"
    assert scheduler_sentiment.run_news_article_categorization() == 0
    assert scheduler_sentiment.run_source_sentiment_backfill(["test"]) == 0
    assert scheduler_translate_news.run_translate_pending()["fetched"] == 0
    assert scheduler_translate_news.auto_translate_for_ids([1])["attempted"] == 0
    with trial.scope(OWNER, "chat"):
        chain = get_llm_provider("other")
        assert chain.provider_names == ["minimax"]
        with trial.scope(OTHER, "chat"), pytest.raises(trial.TrialPaused):
            chain.chat([])
    assert not chain.is_available
    assert trial.report()["5h"]["attempts"] == 0


def test_subscription_does_not_impose_local_attempt_or_watermark_limits(gate, monkeypatch):
    monkeypatch.setattr(trial, "_fetch", lambda: 1 / 0)
    gate.set(trial.PREFIX + "quota", '{"five_pct":97,"week_pct":98}')
    with trial.scope(OWNER, "translate"):
        for _ in range(50):
            with trial.reservation() as event:
                event.update(input=2, output=3)
    assert trial.state() == {}
    assert trial.report()["7d"]["tokens"] == {"input": 100, "output": 150}
    gate.delete(trial.PREFIX + "quota")
    with trial.scope(OWNER, "chat"), trial.reservation():
        pass
    assert trial.report()["5h"]["attempts"] == 51


def test_plan_pause_follows_real_reset(gate, monkeypatch):
    import time

    reset = int(time.time()) + 244
    monkeypatch.setattr(trial, "quota", lambda r: {"five_end": reset, "week_end": reset + 5000})
    err = RuntimeError("discard")
    err.status_code = 429
    err.body = {"code": 2056}
    with trial.scope(OWNER, "chat"), pytest.raises(trial.TrialPaused), trial.reservation():
        raise err
    assert trial.state()["state"] == "quota"
    assert 240 <= trial.state()["retry_after"] <= 244
    assert trial.report()["5h"]["attempts"] == 1


@pytest.mark.parametrize(
    ("code", "reason"),
    [("1002", "rpm"), ("2046", "tpm"), ("2062", "throttle"), ("2056", "plan"), ("1008", "account")],
)
def test_classification(code, reason):
    error = RuntimeError("sensitive upstream message")
    error.status_code = 429
    error.body = {"error": {"code": code}}
    error.response = SimpleNamespace(headers={"retry-after": "270"})
    assert trial.classify(error) == (reason, 429, code, 271)


def test_cooldown_no_provider_fallback_or_sensitive_telemetry(gate):
    error = RuntimeError("sensitive upstream message")
    error.status_code = 429
    error.response = SimpleNamespace(headers={"retry-after": "270"})
    with trial.scope(OWNER, "chat"), pytest.raises(trial.TrialPaused), trial.reservation():
        raise error
    assert trial.state()["retry_after"] >= 270
    with trial.scope(OWNER, "chat"), pytest.raises(trial.TrialPaused), trial.reservation():
        pytest.fail()
    assert "sensitive" not in str(trial.report())
    assert trial.report()["5h"]["results"] == {"throttle": 1}
    assert trial.report()["5h"]["provider_http"] == {"429": 1}
    assert trial.report()["5h"]["local_blocks"] == {"cooldown": 1}
    with trial.scope(OWNER, "chat"):
        assert trial.preflight_blocked()
    assert trial.report()["5h"]["local_blocks"] == {"cooldown": 1, "preflight_cooldown": 1}


@pytest.fixture
def subscription(gate, monkeypatch, db_session):
    from sqlalchemy.orm import sessionmaker

    from app.core import database
    from app.models.user import User

    monkeypatch.setenv("M3_WORKFLOWS_ENABLED", "1")
    monkeypatch.setenv("MINIMAX_CN_API_KEY", "sk-cp-" + "local-only")
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=db_session.get_bind()))
    db_session.add(User(id=OWNER.id, username="mock", is_active=True, password_hash="disabled"))
    db_session.commit()
    yield db_session


def test_scheduler_rechecks_owner_and_disallows_ark(subscription, monkeypatch):
    from app.models.user import User

    with trial.workflow("rating"):
        assert get_llm_provider().provider_names == ["minimax"]
    with trial.scope(OWNER, "rating"):
        assert not trial.permitted()
    subscription.get(User, OWNER.id).is_active = False
    subscription.commit()
    with pytest.raises(trial.TrialPaused), trial.workflow("digest"):
        pytest.fail()
    monkeypatch.setenv("ALLOY_PERSONAL_TEXT_BACKEND", "ark")
    assert not trial.workflows()


@pytest.mark.parametrize("mode", ["fresh", "failed", "429"])
@pytest.mark.parametrize("target_model", ["MiniMax-M3", "MiniMax-M3.1-Flash"])
def test_digest_real_chain_at_mock_boundary(subscription, monkeypatch, mode, target_model):
    from datetime import datetime
    from unittest.mock import Mock

    from app.api.v1.digest import _to_detail
    from app.models.digest import DailyDigest
    from app.services.digest.collector import SHANGHAI, DigestDataCollector
    from app.services.digest.context import PUBLIC_SCOPE, DigestContext
    from app.services.digest.service import DailyDigestService

    monkeypatch.setenv("MINIMAX_SUBSCRIPTION_DIGEST_MODEL", target_model)
    db = subscription
    day = datetime.now(SHANGHAI).date()
    ctx = DigestContext(
        day,
        *DigestDataCollector.compute_window(day),
        macro={"items": [{"value": 1}]},
        facts={"macro": "测试数据"},
    )
    old = mode != "fresh"
    if old:
        db.add(
            DailyDigest(
                report_date=day,
                status="partial",
                content_md="空",
                summary_md="空",
                data_snapshot_json={"scope": PUBLIC_SCOPE},
                sections_json=[{"status": "failed"}] * 6,
            )
        )
        db.commit()
    calls = []

    def create(**kw):
        assert kw["model"] == target_model
        if target_model == "MiniMax-M3.1-Flash":
            assert kw["extra_body"] == {"reasoning_effort": "low"}
            assert "temperature" not in kw
            assert kw["max_tokens"] == (5048 if len(calls) < 6 else 2648)
        calls.append(kw["max_tokens"])
        if mode == "429":
            error = RuntimeError("redacted")
            error.status_code = 429
            raise error
        return SimpleNamespace(
            model=target_model,
            usage=SimpleNamespace(
                prompt_tokens=5,
                completion_tokens=8,
                prompt_tokens_details=SimpleNamespace(cached_tokens=2),
                completion_tokens_details=SimpleNamespace(reasoning_tokens=0),
            ),
            choices=[
                SimpleNamespace(
                    finish_reason="stop",
                    message=SimpleNamespace(
                        content="测试正文" * 100 if len(calls) <= 6 else "摘要"
                    ),
                )
            ],
        )

    monkeypatch.setattr(
        "app.services.llm.minimax_provider.OpenAI",
        lambda **_: SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create))
        ),
    )
    service = DailyDigestService(db, collector=SimpleNamespace(collect=lambda d: ctx))
    service.notify = Mock()
    if mode == "429":
        with pytest.raises(trial.TrialPaused):
            service.generate(day, repair_failed=True)
        assert len(calls) == 1 and db.query(DailyDigest).one().content_md == "空"
    else:
        row = service.generate(day, repair_failed=old)
        assert row.summary_md == "摘要" and row.llm_model == target_model
        assert row.status == "partial" and len(row.sections_json) == 6
        assert ("prior_failed_run" in row.data_snapshot_json) == old
        assert "prior_failed_run" not in _to_detail(row).data_snapshot_json
        with pytest.raises(ValueError, match="protected"):
            service.generate(day, repair_failed=True)
        assert len(calls) == 7
        digest = trial.report()["5h"]["by_workflow"]["digest"]
        assert digest["ok"] == digest["calls"] == 7
        assert digest["tokens"] == {
            "input": {"total": 35, "reported_calls": 7},
            "output": {"total": 56, "reported_calls": 7},
            "cached_input": {"total": 14, "reported_calls": 7},
            "reasoning_output": {"total": 0, "reported_calls": 7},
        }
    service.notify.assert_not_called()


@pytest.mark.parametrize("rating_model", ["MiniMax-M3", "DeepSeek-Flash"])
def test_fresh_rating_writes_once_then_summary_and_translation(subscription, monkeypatch, rating_model):
    monkeypatch.setenv("MINIMAX_SUBSCRIPTION_RATING_MODEL", rating_model)
    from datetime import UTC, datetime, timedelta

    from sqlalchemy.orm import sessionmaker

    from app.services.news import scheduler_jobs
    from app.services.news._model_loader import NewsArticle

    db = subscription
    NewsArticle.__table__.create(db.get_bind(), checkfirst=True)
    monkeypatch.setattr(scheduler_sentiment, "SessionLocal", sessionmaker(bind=db.get_bind()))
    token = uuid4().hex
    from app.services.news.acceptance import stamp

    for offset in (0, 2):
        when = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=offset)
        row = NewsArticle(
            source="local",
            source_id=str(offset),
            url="https://example.org/" + token + str(offset),
            url_hash=token + str(offset),
            title="Test news " + token,
            body="Public article example for a local test. " * 8,
            full_content="Public article example for a local test. " * 8,
            full_content_fetched_at=when,
            ai_cleanup_status="cleaned",
            language="en",
            published_at=when,
        )
        stamp(row, "fetch")
        db.add(row)
    db.commit()

    def create(**kw):
        assert kw["model"] == (rating_model if trial.request_kind() == "rating" else "MiniMax-M3")
        assert kw["extra_body"] == {"thinking": {"type": "disabled"}}
        val = {
            "rating": '{"importance":3,"event_category":"macro","symbols":[{"symbol":"5026.T"}]}',
            "news_summary": "测试中文摘要内容，仅用于验证持久化与单次调用。",
            "news_translate": "测试翻译正文。",
        }[trial.request_kind()]
        return SimpleNamespace(
            model=kw["model"],
            usage=SimpleNamespace(prompt_tokens=5, completion_tokens=8),
            choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=val))],
        )

    monkeypatch.setattr(
        "app.services.llm.minimax_provider.OpenAI",
        lambda **_: SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create))
        ),
    )
    assert scheduler_sentiment.run_news_article_categorization() == 1
    assert scheduler_sentiment.run_news_article_categorization() == 0
    assert scheduler_sentiment.run_source_sentiment_backfill(["local"]) == 0
    new = db.query(NewsArticle).filter_by(source_id="0").one()
    assert new.importance == 3 and new.sentiment_processed_at
    assert db.query(NewsArticle).filter_by(source_id="2").one().importance is None
    assert scheduler_jobs.run_summarize_pending_job.__wrapped__()["written"] == 1
    assert scheduler_jobs.run_translate_pending_job.__wrapped__()["written"] == 1
    db.refresh(new)
    assert new.summary_zh and new.title_zh
    assert trial.report()["5h"]["actions"]["rating"] == 1
    assert trial.report()["rating_ticks"]["1h"] == {"written": 1, "no_claim": 1}


def test_usage_detail_absence_is_unknown_and_writes_are_independent():
    stats = trial._by_workflow(
        [
            {"kind": "rating", "result": "ok", "input": 3, "output": 1},
            {"kind": "rating", "result": "throttle", "http": 429},
        ],
        [{"kind": "news_summary", "selected": 1, "cached": 1, "saved": 0}],
    )
    assert stats["rating"]["http_429"] == 1
    assert stats["rating"]["tokens"]["input"] == {"total": 3, "reported_calls": 1}
    assert stats["rating"]["tokens"]["cached_input"] == {"total": None, "reported_calls": 0}
    assert stats["rating"]["writes"] is None
    assert stats["news_summary"]["calls"] == 0
    assert stats["news_summary"]["writes"] == {"selected": 1, "cached": 1, "saved": 0}


def test_deepseek_is_not_a_general_subscription_override(subscription, monkeypatch):
    from app.services.llm.minimax_provider import MiniMaxProvider

    monkeypatch.setenv("MINIMAX_SUBSCRIPTION_RATING_MODEL", "DeepSeek-Flash")
    with trial.workflow("rating"):
        scoped = MiniMaxProvider()
        assert scoped.model == "DeepSeek-Flash"
    with trial.workflow("digest"):
        assert MiniMaxProvider(model="DeepSeek-Flash").model == "MiniMax-M3"
        with pytest.raises(trial.TrialPaused, match="scope changed"):
            scoped.complete("test")
    with trial.scope(OWNER, "chat"):
        assert MiniMaxProvider(model="DeepSeek-Flash").model == "MiniMax-M3"
    monkeypatch.setenv("MINIMAX_SUBSCRIPTION_RATING_MODEL", "unapproved-model")
    with trial.workflow("rating"), pytest.raises(trial.TrialPaused, match="Unknown"):
        MiniMaxProvider()
    assert trial.report()["5h"]["attempts"] == 0


def test_subscription_rating_rejects_wrong_model_without_retry(subscription, monkeypatch):
    from app.services.llm.minimax_provider import MiniMaxProvider

    monkeypatch.setenv("MINIMAX_SUBSCRIPTION_RATING_MODEL", "DeepSeek-Flash")

    def create(**kwargs):
        assert kwargs["model"] == "DeepSeek-Flash"
        return SimpleNamespace(model="MiniMax-M3", usage=None, choices=[])

    with trial.workflow("rating"):
        provider = MiniMaxProvider()
        monkeypatch.setattr(provider._client.chat.completions, "create", create)
        with pytest.raises(trial.TrialPaused):
            provider.complete("test")
    stats = trial.report()["5h"]["by_workflow"]["rating"]
    assert stats["calls"] == 1 and stats["ok"] == 0
    assert stats["requested_models"] == {"DeepSeek-Flash": 1}


def test_subscription_filters_unlisted_and_unrequested_sentiment(subscription):
    from app.models.etf import ETFInfo
    from app.services.news.sentiment.sentiment_pipeline import PipelineResult, SentimentPipeline

    subscription.add(ETFInfo(code="AAPL.US", name="Apple"))
    subscription.commit()
    with trial.workflow("rating"):
        pipeline = SentimentPipeline(subscription)
        result = PipelineResult(
            url="https://example.org/article",
            success=True,
            entity={"symbols": [None, {"symbol": "5026.T"}, {"symbol": "AAPL"}]},
            sentiment=[
                {"symbol": "5026.T", "score": 0.4},
                {"symbol": "AAPL.US", "score": 0.1},
                {"symbol": "MSFT", "score": -1},
            ],
        )
        pipeline._filter_cached_symbols(result, "$AAPL")
        assert result.symbols == ["AAPL"]
        assert result.entity["symbols"] == [{"symbol": "AAPL"}]
        assert result.sentiment == [{"symbol": "AAPL.US", "score": 0.1}]


def test_subscription_cached_entity_requires_evidence(subscription):
    from app.models.etf import ETFInfo
    from app.services.news.sentiment.sentiment_pipeline import PipelineResult, SentimentPipeline

    subscription.add(ETFInfo(code="INTC.US", name="Intel Corporation", market="US"))
    subscription.commit()
    with trial.workflow("rating"):
        pipeline = SentimentPipeline(subscription)
        for text, valid in [("Intel on the ground and INTC", False), ("$INTC.HK", False),
                            ("Intel Corporation", True), ("NASDAQ:INTC", True)]:
            result = PipelineResult(
                url="https://example.org/test", success=True, importance=4,
                entity={"symbols":[{"symbol":"INTC"}]}, sentiment=[{"symbol":"INTC","score":0.4}],
            )
            pipeline._filter_cached_symbols(result, text)
            assert bool(result.symbols) == bool(result.sentiment) == valid
            assert result.importance == 4


@pytest.mark.parametrize("candidate", ["MiniMax-M4-Highspeed", "DeepSeek-Flash", "unknown"])
def test_digest_unapproved_model_never_calls_provider(subscription, monkeypatch, candidate):
    from app.services.llm.minimax_provider import MiniMaxProvider

    monkeypatch.setenv("MINIMAX_SUBSCRIPTION_DIGEST_MODEL", candidate)
    with trial.workflow("digest"), pytest.raises(trial.TrialPaused, match="Unknown"):
        MiniMaxProvider()
    assert trial.report()["5h"]["attempts"] == 0


@pytest.mark.parametrize("fault", ["wrong_model", "length", "empty", "no_usage"])
def test_digest_flash_invalid_response_not_published(subscription, monkeypatch, fault):
    from datetime import datetime

    from app.models.digest import DailyDigest
    from app.services.digest.collector import SHANGHAI, DigestDataCollector
    from app.services.digest.context import DigestContext
    from app.services.digest.service import DailyDigestService

    monkeypatch.setenv("MINIMAX_SUBSCRIPTION_DIGEST_MODEL", "MiniMax-M3.1-Flash")
    day = datetime.now(SHANGHAI).date()
    ctx = DigestContext(day, *DigestDataCollector.compute_window(day), macro={"items": [1]})
    calls = []

    def create(**kwargs):
        calls.append(kwargs["model"])
        return SimpleNamespace(
            model="MiniMax-M3" if fault == "wrong_model" else kwargs["model"],
            usage=None if fault == "no_usage" else SimpleNamespace(prompt_tokens=8, completion_tokens=2),
            choices=[
                SimpleNamespace(
                    finish_reason="length" if fault == "length" else "stop",
                    message=SimpleNamespace(content="<think>hidden</think>" if fault == "empty" else "正文"),
                )
            ],
        )

    monkeypatch.setattr(
        "app.services.llm.minimax_provider.OpenAI",
        lambda **_: SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))),
    )
    service = DailyDigestService(subscription, collector=SimpleNamespace(collect=lambda d: ctx))
    with pytest.raises(trial.TrialPaused):
        service.generate(day)
    assert calls == ["MiniMax-M3.1-Flash"]
    assert subscription.query(DailyDigest).count() == 0


def test_review_subscription_roles_and_daily_priority(subscription, monkeypatch):
    import json

    from app.services.digest import review

    monkeypatch.setenv("REPORT_DUAL_REVIEW", "1")
    monkeypatch.setenv("MINIMAX_SUBSCRIPTION_REPORT_EVIDENCE_MODEL", "DeepSeek-Flash")
    monkeypatch.setenv("MINIMAX_SUBSCRIPTION_REPORT_REVIEW_MODEL", "MiniMax-M3.1-Flash")
    calls = []

    def create(**kw):
        calls.append(kw["model"])
        request = kw["messages"][-1]["content"]
        if len(calls) == 1:
            assert "待核文字" not in request
            model = "DeepSeek-V4.1-Flash-1214"
            result = {"quote":"原文证据", "finding":"单位为万元"}
        else:
            assert "待核文字" in request
            model = "MiniMax-M3.1-Flash"
            result = {"status":"pass", "reason":"与原料一致"}
        return SimpleNamespace(
            model=model,
            usage=SimpleNamespace(prompt_tokens=5, completion_tokens=8),
            choices=[SimpleNamespace(finish_reason="stop",message=SimpleNamespace(
                content=json.dumps({"a":result})))],
        )

    monkeypatch.setattr("app.services.llm.minimax_provider.OpenAI",
        lambda **_: SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    client = trial.get_redis_client()
    monkeypatch.setattr(client, "exists", (lambda fn: lambda *a: 1 if a==("lock:daily_digest",) else fn(*a))(client.exists))
    monkeypatch.setattr(trial, "get_redis_client", lambda:client)
    rows = [("a","原文证据 1 万元","待核文字 1 万元")]
    assert review.verify(rows)["status"] == "pending"
    with trial.workflow("digest"):
        result = review.verify(rows)
    assert calls == ["DeepSeek-Flash", "MiniMax-M3.1-Flash"]
    assert result["models"] == ["DeepSeek-V4.1-Flash-1214", "MiniMax-M3.1-Flash"]
    assert result["status"] == "passed"


@pytest.mark.parametrize("finish", ["stop", "length"])
def test_daily_evidence_size_and_truncation(subscription, monkeypatch, finish):
    import json

    from app.services.digest import review

    monkeypatch.setenv("REPORT_DUAL_REVIEW", "1")
    monkeypatch.setenv("MINIMAX_SUBSCRIPTION_REPORT_EVIDENCE_MODEL", "DeepSeek-Flash")
    monkeypatch.setenv("MINIMAX_SUBSCRIPTION_REPORT_REVIEW_MODEL", "MiniMax-M3.1-Flash")
    news = "news " + "一条有来源的公开资讯\n" * 570 + "期末证据"
    rows = [
        ("overnight_news", "截至同一时点\n" + news, "稿件甲"),
        ("macro_policy", "宏观指标原文\n" + news, "稿件乙"),
    ]
    calls = []

    def create(**kw):
        calls.append(kw["model"])
        payload = json.loads(kw["messages"][-1]["content"])
        assert payload["共用资讯包"] == news
        assert list(payload["核对项"]) == [r[0] for r in rows]
        assert kw["messages"][-1]["content"].count("期末证据") == (1 if len(calls) == 1 else 3)
        assert "只输出 2 项" in kw["messages"][0]["content"]
        if len(calls) == 1:
            assert kw["max_tokens"] == 4096 and "稿件甲" not in str(payload)
            result = {"quote": "期末证据", "finding": "有来源的文字", "extra": "不应传递"}
        else:
            assert "稿件乙" in str(payload) and "不应传递" not in str(payload)
            result = {"status": "pass", "reason": "证据与稿件相符"}
        return SimpleNamespace(
            model=kw["model"],
            usage=SimpleNamespace(prompt_tokens=8345, completion_tokens=4096 if finish == "length" else 190),
            choices=[SimpleNamespace(
                finish_reason=finish, message=SimpleNamespace(
                    content=json.dumps({k: result for k in payload["核对项"]})
                ),
            )],
        )

    monkeypatch.setattr(
        "app.services.llm.minimax_provider.OpenAI",
        lambda **_: SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))),
    )
    with trial.workflow("digest"):
        verdict = review.verify(rows, shared_news=news)
    if finish == "length":
        assert verdict["status"] == "pending" and verdict["stage"] == "evidence"
        assert verdict["reason"] == "output_truncated" and not verdict["checks"]
        assert calls == ["DeepSeek-Flash"]
        assert trial.state() == {}  # Truncation must not block unrelated jobs.
    else:
        assert verdict["status"] == "passed" and len(verdict["checks"]) == 2
        assert calls == ["DeepSeek-Flash", "MiniMax-M3.1-Flash"]


@pytest.mark.parametrize(
    ("body", "hint"),
    [
        ({"error": {"param": "messages", "message": "private data"}}, "messages"),
        ({"detail": [{"loc": ["body", "max_tokens"], "input": "private data"}]}, "max_tokens"),
        ({"error": {"code": "context_length_exceeded"}}, "context_length_exceeded"),
        ({"detail": [{"loc": ["body", "messages", 1, "content"]}]}, "messages"),
        ({"detail": [{"loc": ["body", "messages"]}, {"loc": ["body", "model"]}]}, "multiple"),
        ({"detail": [{"loc": ["body", "private data"]}]}, "unspecified"),
        ({"error": {"param": ["private data"], "code": {"field": "private data"}}}, "unspecified"),
        ("private data describing max_tokens", "unspecified"),
    ],
)
def test_422_telemetry_is_bounded_and_does_not_retry(subscription, monkeypatch, body, hint):
    from app.services.llm.minimax_provider import MiniMaxProvider

    attempts = []

    def create(**kwargs):
        attempts.append(kwargs["model"])
        exc = RuntimeError("private data")
        exc.status_code = 422
        exc.body = body
        exc.response = SimpleNamespace(headers={"retry-after": "150"})
        raise exc

    with trial.workflow("news_translate"):
        provider = MiniMaxProvider()
        monkeypatch.setattr(provider._client.chat.completions, "create", create)
        with pytest.raises(trial.BatchRejected):
            provider.complete("private data", max_tokens=2048)
        with pytest.raises(trial.TrialPaused) as blocked:
            provider.complete("private data", max_tokens=2048)
        assert not isinstance(blocked.value, trial.BatchRejected)
    window = trial.report()["5h"]
    stats = window["by_workflow"]["news_translate"]
    assert len(attempts) == stats["calls"] == stats["http_422"] == 1
    assert stats["http_429"] == stats["ok"] == 0
    assert stats["validation_422"] == {hint: 1}
    assert stats["invalid_http_200"] == 0
    assert window["local_blocks"] == {"cooldown": 1}
    assert trial.state()["retry_after"] >= 149
    events = trial.get_redis_client().lrange(trial.PREFIX + "events", 0, -1)
    assert "private" not in str(events) + str(window)


def test_workflow_breakdown_legacy_events_separate_http_and_output():
    rows = [
        {"kind": "news_translate", "http": 422, "result": "upstream"},
        {"kind": "news_translate", "http": 422, "result": "upstream", "validation": "private"},
        {"kind": "news_translate", "http": 200, "result": "invalid_output", "finish": "length"},
        {"kind": "news_translate", "http": 200, "result": "invalid_output", "finish": "private"},
        {"kind": "news_translate", "http": 200, "result": "ok", "finish": "stop"},
    ]
    stats = trial._by_workflow(rows, [])["news_translate"]
    assert stats["http_422"] == 2 and stats["validation_422"] == {"unrecorded": 2}
    assert stats["ok"] == 1 and stats["invalid_http_200"] == 2
    assert stats["invalid_finish"] == {"length": 1, "unknown": 1}
    assert stats["writes"] is None and "private" not in str(stats)


def test_subsecond_pause_defers_before_translation_selection(subscription, gate, monkeypatch):
    from app.models.etl import ETLLog
    from app.services.news import batch_translation, scheduler_jobs

    monkeypatch.setattr(batch_translation, "run_batch", lambda: pytest.fail("selected during pause"))
    key = trial.PREFIX + "pause"
    gate.set(key, "plan", px=420)
    assert gate.ttl(key) == 0 and gate.exists(key)
    assert trial.state() == {"available": False, "state": "quota", "retry_after": 1}
    assert trial.report()["pause_seconds"] == 1
    scheduler_jobs.run_multilingual_translation()
    row = subscription.query(ETLLog).one()
    assert row.status == "skipped" and row.extra_data["reason"] == "subscription_cooldown"
    assert not gate.exists(trial.PREFIX + "attempts", trial.PREFIX + "events")
    assert 0 < gate.pttl(key) <= 420
    gate.delete(key)
    assert trial.state() == {}


def test_non_expiring_pause_does_not_show_ready(gate):
    gate.set(trial.PREFIX + "pause", "upstream")
    assert trial.state() == {"available": False, "state": "unknown"}
    assert trial.report()["pause_seconds"] is None


@pytest.mark.parametrize(
    ("event", "status", "reason", "calls"),
    [
        ("pause", "skipped", "subscription_cooldown", 0),
        ("digest", "skipped", "generation_busy", 0),
        ("upstream", "failed", "BatchRejected", 1),
        ("control", "failed", "TrialPaused", 0),
    ],
)
def test_translation_race_is_not_an_upstream_attempt(
    subscription, gate, monkeypatch, event, status, reason, calls
):
    from app.models.etl import ETLLog
    from app.services.news import batch_translation, scheduler_jobs

    def submit():
        if event == "pause":
            gate.set(trial.PREFIX + "pause", "upstream", ex=90)
        elif event == "digest":
            gate.set("lock:daily_digest", "1", ex=2)
        elif event == "control":
            raise trial.TrialPaused("untrusted detail")
        with trial.reservation():
            reject = RuntimeError("untrusted detail")
            reject.status_code = 422
            raise reject

    monkeypatch.setattr(batch_translation, "run_batch", submit)
    scheduler_jobs.run_multilingual_translation()
    row = subscription.query(ETLLog).one()
    assert (row.status, row.records_count) == (status, 0)
    assert (row.error_msg or row.extra_data["reason"]) == reason
    assert gate.llen(trial.PREFIX + "events") == calls
    assert gate.zcard(trial.PREFIX + "attempts") == calls


@pytest.mark.parametrize("registered", [True, False])
def test_live_rating_phase_survives_startup_stagger(subscription, monkeypatch, registered):
    from datetime import UTC, datetime, timedelta

    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.interval import IntervalTrigger

    from app.core import scheduler as core

    clock = BackgroundScheduler(timezone="Asia/Shanghai")
    monkeypatch.setattr(core, "scheduler", clock)
    monkeypatch.setattr(core, "_rss_last_starts", lambda *a: {})
    monkeypatch.setattr(core, "cleanup_stuck_etl_jobs", lambda: 0)
    monkeypatch.setattr(core, "_scheduler_heartbeat", lambda: None)
    monkeypatch.setattr(core.activity, "attach", lambda *a: None)
    monkeypatch.setattr(clock, "start", lambda: None)
    monkeypatch.setenv("NEWS_MULTILINGUAL_TRANSLATION", "1" if registered else "0")
    monkeypatch.setenv("NEWS_SPACED_DRAINS", "1")
    now = datetime.now(UTC)
    core.init_scheduler()
    assert not clock.running
    summary = clock.get_job("news_summarize_10m")
    if registered:
        due = summary.trigger.get_next_fire_time(None, now)
        assert due.second == 23 and due.minute % 3 == 0 and summary.max_instances == 1
    else:
        assert isinstance(summary.trigger, IntervalTrigger)
    rating = clock.get_job("news_article_categorization_1m")
    assert rating.max_instances == 1 and rating.coalesce
    assert isinstance(clock.get_job("news_sentiment_backfill_6h").trigger, IntervalTrigger)
    if not registered:
        assert isinstance(rating.trigger, IntervalTrigger)
        assert clock.get_job("news_translate_10m") is not None
        assert clock.get_job("news_translate_multilingual_1m") is None
        return
    assert isinstance(rating.trigger, CronTrigger)
    first = rating.trigger.get_next_fire_time(None, now)
    assert first.second == 10 and first >= now + timedelta(seconds=60)
    assert not hasattr(rating, "next_run_time")  # Not rescheduled by startup staggering.
    second = rating.trigger.get_next_fire_time(first, first)
    assert second - first == timedelta(seconds=60)
    translation = clock.get_job("news_translate_multilingual_1m").trigger
    assert translation.get_next_fire_time(None, first) - first == timedelta(seconds=27)


def test_rating_deferrals_are_not_provider_failures(subscription, gate, monkeypatch):
    from unittest.mock import Mock

    claim = Mock(side_effect=AssertionError("no claims during deferral"))
    monkeypatch.setattr(scheduler_sentiment, "_claim_articles", claim)
    gate.set(trial.PREFIX + "pause", "throttle", ex=60)
    assert scheduler_sentiment.run_news_article_categorization() == 0
    gate.delete(trial.PREFIX + "pause")
    gate.set(trial.PREFIX + "inflight", "busy", ex=60)
    try:
        assert scheduler_sentiment.run_news_article_categorization() == 0
    finally:
        gate.delete(trial.PREFIX + "inflight")
    assert scheduler_sentiment.run_source_sentiment_backfill(["local"]) == 0
    claim.assert_not_called()
    report = trial.report()
    assert report["rating_ticks"]["1h"] == {"generation_busy": 1, "subscription_cooldown": 1}
    assert not report["5h"]["attempts"] and not report["5h"]["by_workflow"]


def test_rating_tick_uses_confirmed_rows_and_preserves_cap(subscription, monkeypatch):
    from unittest.mock import Mock

    process = Mock(side_effect=[(0, "unwritten"), RuntimeError("private-example")])
    monkeypatch.setattr(scheduler_sentiment, "_process_claims", process)
    assert scheduler_sentiment.run_news_article_categorization(limit=25) == 0
    process.assert_called_once_with(1, None)
    with pytest.raises(RuntimeError):
        scheduler_sentiment.run_news_article_categorization()
    report = trial.report()
    assert report["rating_ticks"]["1h"] == {"unwritten": 1, "error": 1}
    assert "private-example" not in str(report)


def test_rating_tick_telemetry_is_bounded_and_optional(subscription, gate, monkeypatch):
    import json
    import time

    key = trial.PREFIX + "rating_ticks"
    now = int(time.time())
    for sec in (0, 3700, 18100, 86410, -99):
        gate.lpush(key, json.dumps({"at": now - sec, "outcome": "written"}))
    gate.lpush(key, "bad", json.dumps({"at": now, "outcome": "private-example"}))
    trial.record_rating_tick("private-example")
    assert gate.llen(key) == 7
    ticks = trial.report()["rating_ticks"]
    assert ticks == {"1h": {"written": 1}, "5h": {"written": 2}, "24h": {"written": 3}}

    def unavailable(*args, **kwargs):
        raise ConnectionError("not logged")

    monkeypatch.setattr(trial, "_append", unavailable)
    trial.record_rating_tick("written")


def test_translation_payload_cooldown_does_not_block_digest(subscription):
    with trial.workflow("news_translate"):
        with pytest.raises(trial.BatchRejected), trial.reservation():
            error = RuntimeError("payload")
            error.status_code = 422
            raise error
        with pytest.raises(trial.SlotDeferred), trial.reservation():
            pytest.fail("Do not retry the rejected batch")
    with trial.workflow("digest"):
        assert not trial.preflight_blocked()
        with trial.reservation() as event:
            assert event["kind"] == "digest"


@pytest.mark.parametrize(
    ("minute", "end", "saved", "scheduled", "expect"),
    [(1, 13, 1, True, 2), (1, 20, 1, True, 1), (0, 12, 1, True, 1),
     (2, 13, 0, True, 0), (2, 15, 1, False, 1), (2, 75, 1, True, 1)],
)
def test_spare_rating_requires_success_and_free_phase(
    monkeypatch, minute, end, saved, scheduled, expect
):
    from datetime import UTC, datetime, timedelta
    from unittest.mock import Mock

    from app.services.news.sentiment import scheduler_sentiment as jobs

    base = datetime(2026, 12, 30, 3, minute, tzinfo=UTC)
    clock = Mock()
    clock.now.side_effect = [base + timedelta(seconds=n) for n in (10, end)]
    monkeypatch.setattr(jobs, "datetime", clock)
    monkeypatch.setattr(trial, "spaced_news", lambda: True)
    process = Mock(return_value=saved)
    monkeypatch.setattr(jobs, "_rate_pending", process)
    assert jobs.run_news_article_categorization(10, scheduled=scheduled) == expect
    assert process.call_count == max(expect, 1)


@pytest.mark.parametrize("status, eligible", [(503, True), (429, False), (401, False), (422, False)])
def test_transient_daily_gateway_obeys_global_pause(subscription, gate, status, eligible):
    error = RuntimeError("private")
    error.status_code = status
    with pytest.raises(trial.TrialPaused) as caught, trial.workflow("digest"), trial.workflow(
        "report_review"
    ), trial.reservation():
        raise error
    assert isinstance(caught.value, trial.ReviewUpstreamDelay) is eligible
    assert gate.ttl(trial.PREFIX + "pause") > 0
    if eligible:
        assert caught.value.seconds == 90
    assert "private" not in str(caught.value)


def test_m4_editor_requires_digest_and_cannot_replace_review(subscription, monkeypatch):
    from app.services.digest import review
    from app.services.llm.minimax_provider import subscription_model

    monkeypatch.setenv("MINIMAX_SUBSCRIPTION_REPORT_EDIT_MODEL", "MiniMax-M4")
    monkeypatch.setenv("MINIMAX_SUBSCRIPTION_REPORT_REVIEW_MODEL", "MiniMax-M3.1-Flash")
    with trial.scope(OWNER, "report_edit"):
        assert not trial.permitted()
    with pytest.raises(trial.TrialPaused), trial.workflow("report_edit"):
        pytest.fail("editor allowed outside digest")
    calls = []

    def create(**kw):
        calls.append(kw)
        return SimpleNamespace(
            model="MiniMax-M4",
            usage=SimpleNamespace(prompt_tokens=45, completion_tokens=33),
            choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content='{"ok":1}'))],
        )

    endpoint = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr("app.services.llm.minimax_provider.OpenAI", lambda **_: endpoint)
    models = {}
    with trial.workflow("digest"):
        assert review._call("report_edit", "edit", {}, models) == {"ok": 1}
        assert trial.request_kind() == "digest"
        with trial.workflow("report_review"):
            assert subscription_model() == "MiniMax-M3.1-Flash"
            monkeypatch.setenv("MINIMAX_SUBSCRIPTION_REPORT_REVIEW_MODEL", "MiniMax-M4")
            with pytest.raises(trial.TrialPaused):
                subscription_model()
        with trial.workflow("report_edit"):
            monkeypatch.setenv("MINIMAX_SUBSCRIPTION_REPORT_EDIT_MODEL", "MiniMax-M3.1-Flash")
            assert subscription_model() == "MiniMax-M3.1-Flash"
    assert models == {"report_edit": "MiniMax-M4"}
    assert len(calls) == 1 and calls[0]["model"] == "MiniMax-M4"
    assert calls[0]["extra_body"] == {"reasoning_effort": "low"}
    assert calls[0]["max_tokens"] == 4248


def test_m4_note_cache_isolated_from_flash_and_other_users(subscription, monkeypatch):
    from unittest.mock import Mock

    from app.core.exceptions import DataProviderError
    from app.services.llm import llm_service

    provider = Mock()
    provider.complete.side_effect = ["flash note", "m4 note"]
    cache = {}
    monkeypatch.setattr(llm_service, "cache_get", cache.get)
    monkeypatch.setattr(llm_service, "cache_set", lambda k, v, ttl: cache.update({k: v}))
    service = llm_service.LLMService(provider)
    with trial.scope(OWNER, "research"):
        for model, answer in [
            ("MiniMax-M3.1-Flash", "flash note"),
            ("MiniMax-M4", "m4 note"),
            ("MiniMax-M4", "m4 note"),
            ("MiniMax-M3.1-Flash", "flash note"),
        ]:
            monkeypatch.setenv("MINIMAX_SUBSCRIPTION_RESEARCH_MODEL", model)
            assert service.complete_with_cache("same input") == answer
    with trial.scope(OTHER, "research"), pytest.raises(DataProviderError):
        service.complete_with_cache("same input")
    assert provider.complete.call_count == 2


def test_m4_editor_length_includes_thinking(subscription, monkeypatch):
    from app.services.digest import correction, review

    monkeypatch.setenv("MINIMAX_SUBSCRIPTION_REPORT_EDIT_MODEL", "MiniMax-M4")
    calls = []

    def create(**kw):
        calls.append(kw["max_tokens"])
        return SimpleNamespace(
            model="MiniMax-M4",
            usage=SimpleNamespace(
                prompt_tokens=3265, completion_tokens=4248,
                completion_tokens_details=SimpleNamespace(reasoning_tokens=4248),
            ),
            choices=[SimpleNamespace(finish_reason="length", message=SimpleNamespace(content=""))],
        )

    endpoint = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr("app.services.llm.minimax_provider.OpenAI", lambda **_: endpoint)
    models = correction.EditorModels()
    with trial.workflow("digest"), pytest.raises(trial.OutputTruncated):
        review._call("report_edit", "edit", {}, models)
    assert calls == [4248] and models.usage["non_reasoning_output"] == 0
    assert models.usage["reasoning_output"] == 4248 and models.usage["finish"] == "length"
