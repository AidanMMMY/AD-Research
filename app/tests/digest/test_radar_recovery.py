"""No live lease, model, DB or mail. Reproduce a 13-check monthly/quarterly report."""

import json
import re
from contextlib import nullcontext
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.services.digest import kimi_review, review
from app.services.digest import review_recovery as recovery
from app.services.llm import trial


@pytest.fixture
def radar(monkeypatch):
    monkeypatch.setenv("REPORT_DUAL_REVIEW", "1")
    monkeypatch.setenv("REPORT_KIMI_ENABLED", "1")
    monkeypatch.setenv("RADAR_REVIEW_RECOVERY", "1")
    monkeypatch.setenv("RADAR_INDEXED_EVIDENCE", "1")
    monkeypatch.setattr(recovery, "_today", lambda: date(2027, 1, 1))
    monkeypatch.setattr(trial, "workflows", lambda: True)
    monkeypatch.setattr(trial, "preflight_blocked", lambda: False)
    redis = Mock()
    redis.ttl.return_value = 1800
    redis.exists.return_value = False
    redis.set.side_effect = [True, False]
    redis.get.return_value = "our-owner"
    monkeypatch.setattr(recovery, "get_redis_client", lambda: redis)
    payload = {
        "topics": [
            {
                "key": f"主题{i}",
                "question": "是否获得订单？",
                "risk": "尚属意向",
                "evidence": [
                    {
                        "source": "press",
                        "published": "2026-12-22",
                        "title": f'公司{i} 签署 "意向书"',
                    }
                ],
            }
            for i in range(12)
        ],
        "overview_keys": ["主题0"],
        "headline": "意向与订单",
        "summary": "仍需核对",
        "days": 31,
        "calendar_days": 31,
        "period": "month",
        "archive": False,
        "version": 1,
        "cutoff": "2027-01-01",
        "truncated": False,
    }

    def token(lock):
        return "our-owner" if lock == payload["period"] + "ly_opportunity_radar" else None

    monkeypatch.setattr(recovery, "current_lock_token", token)
    clock = Mock()
    monkeypatch.setattr(recovery, "time", clock)
    third = Mock(return_value={"status": "pending", "reason": "budget"})
    monkeypatch.setattr(kimi_review, "_judge", third)
    bad = {5: '{"T9":"private-draft"'}
    calls = []
    statuses = {}

    def provider():
        def complete(content, *, system, **kwargs):
            calls.append((content, system, kwargs))
            fault = bad.get(len(calls))
            if isinstance(fault, Exception):
                raise fault
            if fault is not None:
                return fault
            items = json.loads(content)
            if isinstance(next(iter(items.values())), str):
                result = {
                    key: {"source": int(re.match(r"\[(\d+)\]", text)[1]), "finding": "仍属计划阶段"}
                    for key, text in items.items()
                }
            else:
                result = {
                    key: {"status": statuses.get(key, "pass"), "reason": "仍属合作意向"}
                    for key in items
                }
            return json.dumps(result)

        # Choose the scheduled model from the trusted workflow context below.
        model = "DeepSeek-Flash" if current[0] == "report_evidence" else "MiniMax-M3.1-Flash"
        return SimpleNamespace(
            complete=complete, model=model, returned_model=model, is_available=True
        )

    current = []

    def workflow(kind):
        current[:] = [kind]
        return nullcontext()

    monkeypatch.setattr(trial, "workflow", workflow)
    monkeypatch.setattr(review, "MiniMaxProvider", provider)
    return SimpleNamespace(
        payload=payload,
        run=lambda: review.review_radar(payload),
        calls=calls,
        redis=redis,
        bad=bad,
        clock=clock,
        statuses=statuses,
        third=third,
    )


@pytest.mark.parametrize(
    "period,n,batch,stage", [("month", 5, 3, "evidence"), ("quarter", 4, 2, "review")]
)
def test_exact_failed_step_only_and_real_hold_preserved(radar, period, n, batch, stage):
    radar.payload["period"] = period
    radar.bad[n] = radar.bad.pop(5)
    radar.statuses["T1"] = "conflict"
    radar.third.return_value = {"status": "passed"}
    verdict = radar.run()
    assert verdict["status"] == "held" and len(verdict["checks"]) == 13
    assert verdict["checks"][0]["status"] == "conflict"
    assert verdict["recovery"] == {
        "status": "validated",
        "cause": "invalid_json",
        "json_issue": "comma",
        "stage": stage,
        "batch": batch,
    }
    assert len(radar.calls) == 9
    old, retried = radar.calls[n - 1 : n + 1]
    assert old[0] == retried[0] and old[2] == retried[2]
    assert "未通过 JSON 解析" in retried[1] and "未通过 JSON 解析" not in old[1]
    assert "private-draft" not in str(radar.calls) + str(verdict)
    radar.clock.sleep.assert_called_once_with(5)
    radar.third.assert_called_once()
    args, kwargs = radar.redis.set.call_args
    assert args[0] == f"radar:review:retry:v1:{period}:2027-01-01"
    assert len(args[1]) == 64 and kwargs == {"nx": True, "ex": 172800}
    assert not kimi_review.approved(verdict)


@pytest.mark.parametrize(
    "fault",
    [
        '{"T9":1,"T9":2}',
        '{"T9":NaN}',
        "{}",
        trial.TrialPaused(),
        trial.OutputTruncated(),
        trial.ReviewUpstreamDelay(30),
        TimeoutError(),
    ],
)
def test_no_syntax_retry_for_ambiguity_bad_selection_or_provider_failures(radar, fault):
    radar.bad[5] = fault
    verdict = radar.run()
    assert verdict["status"] == "pending" and verdict["completed"] == 8
    assert len(radar.calls) == 5
    radar.redis.set.assert_not_called()
    radar.third.assert_not_called()


@pytest.mark.parametrize(
    "mode",
    [
        "old",
        "archive",
        "revision",
        "week",
        "expired",
        "disabled",
        "main",
        "missing",
        "busy",
        "changed",
        "lost",
    ],
)
def test_ineligible_or_expired_checkpoint(radar, monkeypatch, mode):
    if mode == "old":
        radar.payload["cutoff"] = "2026-12-01"
    elif mode == "archive":
        radar.payload["archive"] = True
    elif mode == "revision":
        radar.payload["version"] = 2
    elif mode == "week":
        radar.payload["period"] = "week"
    elif mode == "expired":
        radar.redis.ttl.return_value = 120
    elif mode == "disabled":
        monkeypatch.setenv("RADAR_REVIEW_RECOVERY", "0")
    elif mode == "main":
        radar.redis.exists.return_value = True
    elif mode == "missing":
        monkeypatch.setattr(recovery, "current_lock_token", lambda _: None)
    elif mode == "busy":
        radar.clock.sleep.side_effect = lambda _: setattr(radar.redis.exists, "return_value", True)
    elif mode == "changed":
        radar.clock.sleep.side_effect = lambda _: radar.payload.update(summary="另一版")
    else:
        radar.clock.sleep.side_effect = lambda _: setattr(radar.redis.get, "return_value", "other")
    result = radar.run()
    assert result["status"] == "pending" and len(radar.calls) == 5
    radar.third.assert_not_called()


def test_malformed_twice_budget_shared_and_no_bad_response_repair(radar):
    radar.bad[6] = radar.bad[5]
    result = radar.run()
    assert result["recovery"]["status"] == "attempted" and result["status"] == "pending"
    assert result["completed"] == 8 and len(radar.calls) == 6
    radar.bad[11] = radar.bad[5]
    other = radar.run()
    assert other["recovery"]["status"] == "deferred" and len(radar.calls) == 11
    radar.third.assert_not_called()
    radar.clock.sleep.assert_called_once()


def test_recovered_dual_still_requires_third_and_source_coverage(radar):
    radar.payload.update(days=30)
    result = radar.run()
    assert result["status"] == "pending" and result["dual_status"] == "passed"
    assert result["coverage_gap"] and not kimi_review.approved(result)
    assert len(radar.calls) == 9 and radar.third.call_count == 1


@pytest.mark.parametrize("state", ["lock", "payload", "unchanged"])
def test_stale_during_third_review_cannot_qualify(radar, state):
    def judge(rows, issue):
        if state == "lock":
            radar.redis.get.return_value = "other"
        elif state == "payload":
            radar.payload["topics"][0]["risk"] = "changed"
        return {
            "status": "passed",
            "model": kimi_review.MODEL,
            "checks": [{"key": key, "status": "pass"} for key, _, _ in rows],
        }

    radar.third.side_effect = judge
    result = radar.run()
    assert result["third"]["status"] == "passed"
    if state == "unchanged":
        assert kimi_review.approved(result) and result["recovery"]["status"] == "validated"
        return
    assert result["status"] == "pending" and result["recovery"]["status"] == "deferred"
    assert not kimi_review.approved(result)


@pytest.mark.parametrize(
    "malformed,label",
    [
        ('{"T9":"private', "unterminated_string"),
        ('{"T9":"private\nbody"}', "control_character"),
        ('{"T9":1}{}', "extra_data"),
        ('{"T9":1,}', "property"),
    ],
)
def test_no_private_json_in_syntax_diagnostics(radar, malformed, label):
    radar.bad[5] = malformed
    radar.bad[6] = malformed
    result = radar.run()
    assert result["recovery"]["json_issue"] == result["json_issue"] == label
    assert result["status"] == "pending" and "private" not in str(result)
    radar.third.assert_not_called()
