import json
import sys
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from uuid import uuid4

import httpx
import pytest

from app.scripts import ark_news_pilot
from app.services.llm import ark_pilot as p


@pytest.fixture
def pilot(monkeypatch):
    monkeypatch.setattr(p, "PREFIX", "test:ark:" + uuid4().hex + ":")
    monkeypatch.setenv("ARK_PILOT_ENABLED", "1")
    monkeypatch.setenv("ARK_PILOT_MONTH_CENTS", "100")
    monkeypatch.setenv("ALLOY_ARK_STANDARD_API_KEY", "dummy-local-only")
    monkeypatch.setattr(
        p.httpx, "post", lambda *a, **kw: pytest.fail("unexpected outbound request")
    )
    return p.get_redis_client()


def response(**overrides):
    rating = {
        "symbols": [{"symbol": "AAPL", "market": "us", "confidence": 0.8}],
        "event_category": "earnings",
        "importance": 4,
        "reasoning": "季度披露",
    }
    data = {
        "model": p.MODEL,
        "usage": {"prompt_tokens": 1300, "completion_tokens": 520},
        "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(rating)}}],
    }
    data.update(overrides)
    return httpx.Response(200, json=data)


def test_dry_run_isolated(monkeypatch, capsys, pilot):
    monkeypatch.setattr(sys, "argv", ["trial"])
    monkeypatch.setattr(sys, "stdin", StringIO('{"title":"private-sentinel","body":"body"}'))
    ark_news_pilot.main()
    result = capsys.readouterr().out
    assert json.loads(result)["state"] == "dry_run"
    assert "private-sentinel" not in result
    assert not pilot.exists(*p.ledger_keys())


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("ARK_PILOT_ENABLED", ""),
        ("ARK_PILOT_MONTH_CENTS", "0"),
        ("ARK_PILOT_MONTH_CENTS", "101"),
        ("ALLOY_ARK_STANDARD_API_KEY", ""),
    ],
)
def test_requires_explicit_opt_in(monkeypatch, pilot, field, value):
    monkeypatch.setenv(field, value)
    monkeypatch.setenv("ARK_AGENT_PLAN_API_KEY", "other-dummy")
    with pytest.raises(p.PilotBlocked, match="disabled"):
        p.run_once("one", "two")


def test_concurrent_gate_and_settlement(monkeypatch, pilot):
    calls = []

    def fake(url, **kw):
        calls.append(url)
        assert url == "https://ark.cn-beijing.volces.com/api/v3/chat/completions"
        assert kw["headers"]["Authorization"] == "Bearer dummy-local-only"
        assert kw["json"]["thinking"] == {"type": "disabled"}
        assert not kw["follow_redirects"] and not kw["trust_env"]
        return response()

    monkeypatch.setattr(p.httpx, "post", fake)

    def send(_):
        try:
            return p.run_once("private-sentinel", "two").importance
        except p.PilotBlocked as exc:
            return str(exc)

    with ThreadPoolExecutor(max_workers=5) as pool:
        outcomes = list(pool.map(send, range(5)))
    assert outcomes.count(4) == 1 and outcomes.count("cooldown") == 4 and len(calls) == 1
    for ledger in p.ledger_keys():
        assert pilot.hgetall(ledger) == {
            "units": "24960",
            "attempts": "1",
            "validated": "1",
            "input_tokens": "1300",
            "output_tokens": "520",
        }
    pilot.delete(p.PREFIX + "pause")
    assert send(0) == "duplicate"
    assert all("private-sentinel" not in k for k in pilot.scan_iter(p.PREFIX + "*"))


@pytest.mark.parametrize("index", [0, 1])
def test_daily_monthly(pilot, index):
    pilot.hset(
        p.ledger_keys()[index], "units", (10 if index == 0 else 100) * p.CENT - p.RESERVE + 1
    )
    with pytest.raises(p.PilotBlocked, match="budget"):
        p.run_once("one", "two")
    assert not pilot.exists(p.PREFIX + "pause")


@pytest.mark.parametrize(
    "bad",
    [
        {"model": "fallback"},
        {"usage": None},
        {"choices": []},
        {"choices": [{"finish_reason": "length", "message": {"content": "{}"}}]},
        {"choices": [{"finish_reason": "stop", "message": {"content": " "}}]},
        {"choices": [{"finish_reason": "stop", "message": {"content": '{"importance":5}'}}]},
    ],
)
def test_200_not_enough(pilot, monkeypatch, bad):
    monkeypatch.setattr(p.httpx, "post", lambda *a, **kw: response(**bad))
    with pytest.raises(p.PilotBlocked, match="invalid_output"):
        p.run_once("one", "two")
    assert pilot.hget(p.ledger_keys()[0], "invalid_output") == "1"


def test_no_retries_after_429_or_uncertain_charge(pilot, monkeypatch):
    monkeypatch.setattr(
        p.httpx, "post", lambda *a, **kw: httpx.Response(429, headers={"Retry-After": "7300"})
    )
    with pytest.raises(p.PilotBlocked, match="http_429"):
        p.run_once("one", "two")
    assert pilot.ttl(p.PREFIX + "pause") >= 7298
    assert pilot.hget(p.ledger_keys()[0], "units") == str(p.RESERVE)
    with pytest.raises(p.PilotBlocked, match="cooldown"):
        p.run_once("different", "two")


def test_timeout_and_unavailable_ledger(pilot, monkeypatch):
    def timeout(*args, **kw):
        raise httpx.ReadTimeout("sensitive detail")

    monkeypatch.setattr(p.httpx, "post", timeout)
    with pytest.raises(p.PilotBlocked, match="^network_error$"):
        p.run_once("one", "two")
    assert pilot.hget(p.ledger_keys()[1], "units") == str(p.RESERVE)
    monkeypatch.setattr(p, "get_redis_client", lambda: None)
    with pytest.raises(p.PilotBlocked, match="ledger_unavailable"):
        p.run_once("one", "two")


def test_late_response_keeps_longer_pause(monkeypatch, pilot):
    def slow(*args, **kwargs):
        pilot.set(p.PREFIX + "pause", "another", ex=4000)
        return response()

    monkeypatch.setattr(p.httpx, "post", slow)
    p.run_once("one", "two")
    assert pilot.ttl(p.PREFIX + "pause") > 3990


def test_over_reservation_no_publish(pilot, monkeypatch):
    monkeypatch.setattr(
        p.httpx,
        "post",
        lambda *a, **kw: response(usage={"prompt_tokens": 25000, "completion_tokens": 22}),
    )
    with pytest.raises(p.PilotBlocked, match="over_reserve"):
        p.run_once("one", "two")
    assert int(pilot.hget(p.ledger_keys()[1], "units")) > p.RESERVE
    assert pilot.ttl(p.PREFIX + "pause") > 86000


def test_missing_and_oversize_source(pilot):
    for text, reason in [("  ", "missing_source"), ("中" * 4000, "oversize")]:
        with pytest.raises(p.PilotBlocked, match=reason):
            p.run_once("one", text)
    assert not pilot.exists(*p.ledger_keys())
