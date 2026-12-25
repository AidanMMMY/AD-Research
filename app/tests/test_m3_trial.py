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


def test_reserved_capacity_and_rate(gate):
    with trial.scope(OWNER, "article"):
        for _ in range(3):
            with trial.reservation():
                pass
        with pytest.raises(trial.TrialPaused), trial.reservation():
            pytest.fail()
    with trial.scope(OWNER, "research"):
        with trial.reservation() as event:
            event.update(input=99, output=2)
        with pytest.raises(trial.TrialPaused), trial.reservation():
            pytest.fail()
    assert trial.state()["state"] == "cooldown"
    assert trial.report()["7d"]["tokens"] == {"input": 99, "output": 2}


def test_protect_interactive_and_stop_at_watermark(gate, monkeypatch):
    monkeypatch.setattr(trial, "quota", lambda r: {"five_pct": 60, "week_pct": 10})
    with trial.scope(OWNER, "translate"), pytest.raises(trial.TrialPaused), trial.reservation():
        pytest.fail()
    with trial.scope(OWNER, "chat"), trial.reservation():
        pass
    monkeypatch.setattr(trial, "quota", lambda r: {"five_pct": 10, "week_pct": 85})
    with trial.scope(OWNER, "chat"), pytest.raises(trial.TrialPaused), trial.reservation():
        pytest.fail()
    assert trial.report()["5h"]["attempts"] == 1


def test_failed_read_blocks_spending(gate, monkeypatch):
    monkeypatch.setattr(trial, "_fetch", lambda: 1 / 0)
    with trial.scope(OWNER, "chat"), pytest.raises(trial.TrialPaused), trial.reservation():
        pytest.fail()
    assert not gate.exists(trial.PREFIX + "inflight")
    assert not gate.exists(trial.PREFIX + "attempts")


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
