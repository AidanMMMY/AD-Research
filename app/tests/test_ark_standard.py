"""No network model calls. Exercise the application router and actual Redis scripts."""

from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from app.api.v1.research import get_ai_status
from app.services.llm import ark_standard as ark
from app.services.llm import get_llm_provider, trial
from app.services.news._model_loader import NewsArticle

OWNER = SimpleNamespace(id=73, role="user")
OTHER = SimpleNamespace(id=74, role="admin")


@pytest.fixture
def ledger(monkeypatch):
    monkeypatch.setenv("M3_TRIAL_USER_ID", "73")
    monkeypatch.setenv("ALLOY_PERSONAL_TEXT_BACKEND", "ark")
    monkeypatch.setenv("ALLOY_ARK_ALLOW_BILLING", "1")
    monkeypatch.setenv("ALLOY_ARK_MONTH_CENTS", "50")
    monkeypatch.setenv("ALLOY_ARK_STANDARD_API_KEY", "local-dummy")
    monkeypatch.delenv("ARK_PILOT_ENABLED", raising=False)
    monkeypatch.setattr(ark, "PREFIX", "test:ark:" + uuid4().hex + ":")
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: pytest.fail("unexpected request"))
    r = ark.get_redis_client()
    yield r
    keys = list(r.scan_iter(match=ark.PREFIX + "*"))
    if keys:
        r.delete(*keys)


def reply():
    return {
        "model": ark.MODEL,
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
        "choices": [{"finish_reason": "stop", "message": {"content": "  测试结果  "}}],
    }


def test_default_keeps_m3(monkeypatch, ledger):
    monkeypatch.delenv("ALLOY_PERSONAL_TEXT_BACKEND")
    monkeypatch.setenv("MINIMAX_CN_API_KEY", "local-dummy")
    with trial.scope(OWNER, "research"):
        assert get_llm_provider().provider_names == ["minimax"]
        assert not ark.ArkStandardProvider().is_available


@pytest.mark.parametrize(
    "setting,value",
    [
        ("ALLOY_ARK_ALLOW_BILLING", "0"),
        ("ALLOY_ARK_STANDARD_API_KEY", " "),
        ("ALLOY_ARK_MONTH_CENTS", "0"),
        ("ALLOY_ARK_MONTH_CENTS", "3001"),
        ("ALLOY_ARK_MONTH_CENTS", "x"),
        ("ARK_PILOT_ENABLED", "1"),
    ],
)
def test_missing_gate(monkeypatch, ledger, setting, value):
    monkeypatch.setenv(setting, value)
    assert not get_ai_status(OWNER).available
    with trial.scope(OWNER, "chat"), pytest.raises(trial.TrialPaused):
        ark.ArkStandardProvider().complete("x")
    assert not ledger.exists(*ark.ledger())


def test_owner_only(ledger):
    assert not get_ai_status(OTHER).available
    for actor, kind in ((OTHER, "chat"), (OWNER, "digest"), (OWNER, "backfill")):
        with trial.scope(actor, kind), pytest.raises(trial.TrialPaused):
            get_llm_provider().complete("x")
    assert not ledger.exists(*ark.ledger())


@pytest.mark.parametrize("kind", ["research", "chat", "summary", "translate", "article"])
def test_routing(monkeypatch, ledger, kind):
    assert get_ai_status(OWNER).provider == "ark"
    assert not ledger.exists(*ark.ledger())

    def respond(url, **opts):
        assert url == ark.ENDPOINT
        assert opts["json"]["model"] == ark.MODEL
        assert not opts["follow_redirects"] and not opts["trust_env"]
        assert not opts["json"]["stream"]
        with pytest.raises(trial.TrialPaused):
            get_llm_provider().complete("concurrent")
        return httpx.Response(200, json=reply())

    monkeypatch.setattr(httpx, "post", respond)
    with trial.scope(OWNER, kind):
        p = get_llm_provider()
        assert p.provider_names == ["ark"]
        assert p.chat([{"role": "user", "content": "test"}]) == "测试结果"
        assert p.last_used_provider == "ark"
        assert trial.preflight_blocked()
    for key in ark.ledger():
        assert ledger.hget(key, "validated_" + kind) == "1"
        assert ledger.hget(key, "attempts") == "1"
        assert int(ledger.hget(key, "units")) == 100 * ark.INPUT_UNITS + 20 * ark.OUTPUT_UNITS


@pytest.mark.parametrize("failure", ["mismatch", "usage", "empty", "truncated", "429", "timeout"])
def test_no_retries(monkeypatch, ledger, failure):
    def respond(*args, **kwargs):
        data = reply()
        if failure == "429":
            return httpx.Response(429, headers={"Retry-After": "4500"})
        if failure == "timeout":
            raise httpx.ReadTimeout("redacted")
        if failure == "mismatch":
            data["model"] = "other"
        if failure == "usage":
            del data["usage"]
        if failure == "empty":
            data["choices"][0]["message"]["content"] = "  "
        if failure == "truncated":
            data["choices"][0]["finish_reason"] = "length"
        return httpx.Response(200, json=data)

    monkeypatch.setattr(httpx, "post", respond)
    with trial.scope(OWNER, "research"), pytest.raises(trial.TrialPaused):
        get_llm_provider().complete("x")
    assert ark.state()["retry_after"] >= (4498 if failure == "429" else 598)
    for key in ark.ledger():
        assert ledger.hget(key, "attempts") == "1"
        if failure not in {"empty", "truncated"}:
            assert int(ledger.hget(key, "units")) == ark.RESERVATION


def test_reserve_interactive_budget(ledger):
    month = ark.ledger()[1]
    ledger.hset(month, "units", 31 * ark.CENT)
    with trial.scope(OWNER, "summary"), pytest.raises(trial.TrialPaused):
        get_llm_provider().complete("x")
    assert ark.state() == {}
    ledger.hset(month, "units", 41 * ark.CENT)
    assert ark.state()["state"] == "quota"
    with trial.scope(OWNER, "chat"), pytest.raises(trial.TrialPaused):
        get_llm_provider().complete("x")
    assert not ledger.hexists(month, "attempts")


@pytest.mark.parametrize("kind", ["chat", "research", "translate", "summary"])
def test_personal_business_writeback(monkeypatch, ledger, db_session, kind):
    """Run service persistence with a stub at the HTTP boundary only."""
    import json
    from datetime import UTC, date, datetime, timedelta

    from app.models.etf import ETFInfo, InstrumentDailyBar
    from app.models.research_report import ResearchReport
    from app.services.chat_service import ChatService
    from app.services.news.translation_service import NewsTranslationService
    from app.services.research_report_service import ResearchReportService
    from app.services.research_service import ResearchService

    db = db_session
    today = date.today()
    answer = "测试正文"
    if kind in {"research", "summary"}:
        answer = json.dumps(
            {
                "summary": "测试摘要",
                "content": "测试正文",
                "confidence": 5,
                "sentiment": "neutral",
                "key_points": ["要点"],
            }
        )

    def respond(url, **opts):
        assert url == ark.ENDPOINT and opts["json"]["model"] == ark.MODEL
        data = reply()
        data["choices"][0]["message"]["content"] = answer
        return httpx.Response(200, json=data)

    monkeypatch.setattr(httpx, "post", respond)
    with trial.scope(OWNER, kind):
        if kind == "chat":
            service = ChatService(db)
            session = service.create_session(OWNER.id)
            saved = service.send_message(session.id, "本地测试", user_id=OWNER.id)
            db.refresh(saved)
            assert saved.role == "assistant" and saved.content == answer
        elif kind == "translate":
            saved = NewsArticle(
                source="local",
                source_id="one",
                url="local",
                url_hash="local",
                title="Test",
                body="Test source article.",
                language="en",
                published_at=datetime.now(UTC),
            )
            db.add(saved)
            db.commit()
            service = NewsTranslationService(db)
            service.translate(saved.id)
            db.refresh(saved)
            assert saved.translated_zh == answer and service.translate(saved.id)["cached"]
        elif kind == "summary":
            saved = ResearchReport(
                ts_code="TEST",
                name="示例",
                title="测试标题",
                org_name="测试机构",
                publish_date=today,
            )
            db.add(saved)
            db.commit()
            service = ResearchReportService(db)
            service.summarize_with_deepseek(saved.id)
            db.refresh(saved)
            assert saved.summary == "测试摘要" and saved.key_points == ["要点"]
        else:
            code = "T" + uuid4().hex[:10]
            db.add(ETFInfo(code=code, name="示例", market="A股"))
            for shift in range(7):
                db.add(
                    InstrumentDailyBar(
                        etf_code=code, trade_date=today - timedelta(days=shift), close=10, volume=20
                    )
                )
            db.commit()
            saved = ResearchService(db).generate_daily_note(code, user_id=OWNER.id).note
            assert saved is not None
            db.refresh(saved)
            assert saved.summary == "测试摘要" and saved.content == "测试正文"
    assert ledger.hget(ark.ledger()[0], "attempts") == "1"


def test_ark_readiness_respects_a_live_subsecond_pause(ledger):
    key = ark.PREFIX + "pause"
    ledger.set(key, "1", px=420)
    assert ledger.ttl(key) == 0 and ledger.exists(key)
    assert ark.state() == {"available": False, "state": "cooldown", "retry_after": 1}
    ledger.persist(key)
    assert ark.state() == {"available": False, "state": "unknown"}
    ledger.delete(key)
    assert ark.state() == {}
