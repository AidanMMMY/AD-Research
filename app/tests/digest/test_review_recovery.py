"""Exercise the daily pipeline with isolated responses, clock, lease and once guard."""

import json
import re
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.api.v1.digest import _reader_snapshot
from app.services.digest import kimi_review, review
from app.services.digest import review_recovery as recovery
from app.services.digest.prompts import SECTIONS
from app.services.llm import trial


@pytest.fixture
def morning(monkeypatch):
    monkeypatch.setenv("REPORT_DUAL_REVIEW", "1")
    monkeypatch.setenv("REPORT_KIMI_ENABLED", "1")
    monkeypatch.setenv("DIGEST_REVIEW_RECOVERY", "1")
    monkeypatch.setattr(trial, "request_kind", lambda: "digest")
    monkeypatch.setattr(trial, "preflight_blocked", lambda: False)
    monkeypatch.setattr(trial, "workflows", lambda: True)
    monkeypatch.setattr(recovery, "current_lock_token", lambda _: "first")
    lease = Mock()
    lease.get.return_value = "first"
    lease.ttl.return_value = 1800
    lease.set.side_effect = [True, False]
    monkeypatch.setattr(recovery, "get_redis_client", lambda: lease)
    clock = Mock()
    monkeypatch.setattr(recovery, "time", clock)
    end = datetime.now(recovery._SH).replace(hour=6, minute=30)
    ctx = SimpleNamespace(report_date=end.date(), window_end=end, facts={"news": "旧消息"})
    result = SimpleNamespace(
        content_md="\n\n".join("## " + s.title + "\n\n测试原文" for s in SECTIONS),
        summary_md="测试摘要",
    )
    calls = []
    problems = {4: json.JSONDecodeError("bad", "private-draft", 0)}
    statuses = {}
    third = Mock(return_value={"status": "pending", "reason": "budget"})
    monkeypatch.setattr(kimi_review, "_judge", third)

    instructions = []

    def fake(kind, instruction, data, models):
        instructions.append(instruction)
        calls.append((kind, json.dumps(data, ensure_ascii=False)))
        models[kind] = kind
        if len(calls) in problems:
            raise problems[len(calls)]
        if kind == "report_evidence":
            return {
                k: {
                    "source": int(re.search(r"\[(\d+)\]", data[k]).group(1)),
                    "finding": "逐字复核材料",
                }
                for k in data
            }
        return {k: {"status": statuses.get(k, "pass"), "reason": "与原文相符"} for k in data}

    monkeypatch.setattr(review, "_call", fake)
    return SimpleNamespace(
        run=lambda: review.review_daily(ctx, result),
        redis=lease,
        ctx=ctx,
        clock=clock,
        calls=calls,
        instructions=instructions,
        problems=problems,
        third=third,
        statuses=statuses,
    )


def test_resume_four_of_seven_only_failed_review_and_keep_kimi_pending(morning):
    verdict = morning.run()
    assert len(morning.calls) == 5 and morning.calls[3] == morning.calls[4]
    assert "未通过 JSON 解析" in morning.instructions[4]
    assert "未通过 JSON 解析" not in morning.instructions[3]
    assert "private-draft" not in morning.instructions[4]
    assert [k for k, _ in morning.calls].count("report_evidence") == 2
    assert verdict["recovery"] == {
        "batch": 2,
        "stage": "review",
        "status": "validated",
        "cause": "invalid_json",
        "json_issue": "other",
    }
    assert len(verdict["checks"]) == 7 and verdict["dual_status"] == "passed"
    assert verdict["status"] == "pending" and not kimi_review.approved(verdict)
    morning.third.assert_called_once()
    morning.clock.sleep.assert_called_once_with(5)
    assert len(verdict["input_sha256"]) == 64 and "private-draft" not in str(verdict)
    public = _reader_snapshot(SimpleNamespace(data_snapshot_json={"review": verdict}))
    assert "input_sha256" not in public["review"] and "input_sha256" in verdict
    assert morning.redis.set.call_args.kwargs == {"nx": True, "ex": 172800}


@pytest.mark.parametrize("status", ["conflict", "unknown"])
def test_carry_real_disagreement_through_retry(morning, status):
    morning.statuses[SECTIONS[0].key] = status
    morning.third.return_value = {"status": "passed"}
    verdict = morning.run()
    assert verdict["status"] == "held"
    assert verdict["checks"][0]["status"] == status
    assert not kimi_review.approved(verdict)


@pytest.mark.parametrize(
    "fault",
    [
        review.DuplicateReviewKey(),
        trial.OutputTruncated(),
        trial.TrialPaused(),
        trial.SlotDeferred(busy=False),
        trial.ReviewUpstreamDelay(180),
        TimeoutError(),
    ],
)
def test_no_retry_on_ambiguous_conflicting_or_paused_result(morning, fault):
    morning.problems[4] = fault
    verdict = morning.run()
    assert len(morning.calls) == 4 and verdict["completed"] == 4
    assert verdict["status"] == "pending"
    morning.third.assert_not_called()
    morning.clock.sleep.assert_not_called()


def test_single_day_claim_across_changed_input_and_second_bad_response(morning):
    morning.problems[5] = morning.problems[4]
    first = morning.run()
    assert first["completed"] == 4 and first["recovery"]["status"] == "attempted"
    morning.ctx.facts["news"] = "不应与首版拼接的更新"
    morning.problems[9] = morning.problems[4]
    other = morning.run()
    assert first["input_sha256"] != other["input_sha256"]
    assert other["completed"] == 4 and other["recovery"]["status"] == "deferred"
    assert len(morning.calls) == 9
    assert (
        morning.redis.set.call_args_list[0].args[0] == morning.redis.set.call_args_list[1].args[0]
    )
    morning.third.assert_not_called()


def test_gateway_delay_then_identical_evidence_recovered(morning):
    morning.problems.clear()
    morning.problems[3] = trial.ReviewUpstreamDelay(90)
    verdict = morning.run()
    assert morning.calls[2] == morning.calls[3]
    assert morning.instructions[2] == morning.instructions[3]
    assert verdict["recovery"]["stage"] == "evidence"
    assert verdict["recovery"]["status"] == "validated"
    morning.clock.sleep.assert_called_once_with(91)


@pytest.mark.parametrize(
    "scenario", ["lost", "changed", "expired", "paused", "no_lock", "borrowed", "off"]
)
def test_no_resume_without_owned_snapshot(monkeypatch, morning, scenario):
    if scenario == "lost":
        morning.redis.get.side_effect = ["first", "first", "second"]
    elif scenario == "changed":
        original = recovery.DailyRecovery._owned

        def corrupted(self, wait):
            self.snapshot += " "
            return original(self, wait)

        monkeypatch.setattr(recovery.DailyRecovery, "_owned", corrupted)
    elif scenario == "expired":
        morning.redis.ttl.return_value = 1
    elif scenario == "paused":
        monkeypatch.setattr(trial, "preflight_blocked", lambda: True)
    elif scenario == "borrowed":
        monkeypatch.setattr(recovery, "current_lock_token", lambda _: None)
    elif scenario == "off":
        monkeypatch.setenv("DIGEST_REVIEW_RECOVERY", "0")
    else:
        morning.redis.get.return_value = None
    verdict = morning.run()
    assert verdict["status"] == "pending" and verdict["completed"] == 4
    assert len(morning.calls) == 4
    morning.third.assert_not_called()


def test_lease_is_scoped_to_the_acquiring_context():
    from uuid import uuid4

    from app.core.redis_client import current_lock_token, get_redis_client, redis_lock

    name = "offline-" + uuid4().hex
    with redis_lock(name) as owned:
        assert owned and current_lock_token(name) == get_redis_client().get("lock:" + name)
        with redis_lock(name + "-nested"):
            assert current_lock_token(name)
    assert current_lock_token(name) is None


@pytest.mark.parametrize("source", [True, -1, 0, 2, "1", None, 99])
def test_untrusted_span_id_cannot_cross_sections_or_start_review(monkeypatch, morning, source):
    mock = Mock(
        return_value={
            "x": {"source": source, "finding": "第一条证据"},
            "y": {"source": 2, "finding": "第二条证据"},
        }
    )
    monkeypatch.setattr(review, "_call", mock)
    value = review.verify(
        [("x", "原始证据甲", "第一段"), ("y", "原始证据乙", "第二段")], indexed=True
    )
    assert value["status"] == "pending" and value["reason"] == "quote"
    mock.assert_called_once()


def test_deduplicated_news_is_only_selectable_by_its_source_items(monkeypatch, morning):
    news = 'news A +"原始证据" 5.0% 亿元'
    rows = [("x", "截至 06:30\n" + news, "甲"), ("y", news, "乙"), ("z", "单独原料", "丙")]

    def send(kind, instruction, data, models):
        assert data["共用资讯包"] == "[1] " + news
        assert news not in str(data["核对项"])
        return {k: {"source": 1, "finding": "有出处的证据"} for k in data["核对项"]}

    monkeypatch.setattr(review, "_call", send)
    value = review.verify(rows, indexed=True, shared_news=news)
    assert value["reason"] == "quote" and not value["checks"]


def test_span_returned_to_reviewer_is_verbatim_and_bounded(monkeypatch, morning):
    facts = "一" * 120 + '原始证据 +12.50% "USD"'

    def send(kind, instruction, data, models):
        if kind == "report_evidence":
            return {"x": {"source": 2, "finding": "核对数字与币种"}}
        assert data["x"]["独立核对"]["quote"] == facts[120:]
        assert data["x"]["原料"] == facts
        return {"x": {"status": "unknown", "reason": "证据仍不充分"}}

    monkeypatch.setattr(review, "_call", send)
    value = review.verify([("x", facts, "待查")], indexed=True)
    assert value["status"] == "held" and value["checks"][0]["quote"] == facts[120:]


def test_third_objection_after_compensation_requires_full_new_review(monkeypatch, morning):
    from app.services.digest import correction

    monkeypatch.setenv("REPORT_CORRECTION_ENABLED", "1")
    lock = Mock()
    lock.set.return_value = True
    monkeypatch.setattr(correction, "get_redis_client", lambda: lock)
    keys = [s.key for s in SECTIONS] + ["summary"]

    def decision(status):
        return {
            "status": status,
            "model": kimi_review.MODEL,
            "checks": [
                {
                    "key": key,
                    "status": "unknown" if key == "summary" and status == "held" else "pass",
                }
                for key in keys
            ],
        }

    morning.third.side_effect = [decision("held"), decision("passed")]
    verdict = morning.run()
    assert verdict["status"] == "held" and not kimi_review.approved(verdict)
    meta = {"review": verdict}
    original = SimpleNamespace(
        content_md="\n\n".join("## " + s.title + "\n\n测试原文" for s in SECTIONS),
        summary_md="测试摘要",
        status="success",
    )
    revised = SimpleNamespace(
        content_md="\n\n".join("## " + s.title + "\n\n测试原文" for s in SECTIONS),
        summary_md="经过修订的摘要",
        status="success",
    )
    monkeypatch.setattr(correction, "propose", lambda *_: revised)
    assert correction.revise_daily(morning.ctx, original, meta) is revised
    assert meta["correction"]["status"] == "adopted"
    assert meta["review"]["input_sha256"] != verdict["input_sha256"]
    assert len(morning.calls) == 9 and morning.third.call_count == 2
    assert kimi_review.approved(meta["review"])
    morning.redis.set.assert_called_once()


def test_editor_guard_blocks_drift_or_lease_loss(morning):
    from app.services.digest import correction

    original = SimpleNamespace(
        content_md="\n\n".join("## " + s.title + "\n\n测试原文" for s in SECTIONS),
        summary_md="测试摘要",
    )
    verdict = morning.run()
    check = correction._guard(morning.ctx, original, verdict)
    check()
    with pytest.raises(correction.PatchError, match="input_unavailable"):
        correction._guard(morning.ctx, original, {})
    morning.ctx.facts["news"] = "后补消息"
    with pytest.raises(correction.PatchError, match="lease_or_input_changed"):
        check()
    morning.ctx.facts["news"] = "旧消息"
    morning.redis.get.return_value = "different"
    with pytest.raises(correction.PatchError, match="lease_or_input_changed"):
        check()


def test_rank_guard_distinguishes_model_pass_and_same_market_source(morning, monkeypatch):
    monkeypatch.setenv("REPORT_KIMI_ENABLED", "0")
    morning.ctx.watchlist = {"items": [{"code": "BRK.B.US", "score": {"rank_overall": 2}}]}
    original = SimpleNamespace(
        content_md="\n\n".join(
            "## " + s.title + "\n\n" + (
                "伯克希尔（BRK.B.US）榜单排名第5。" if s.key == "watchlist_lens" else "测试原文"
            ) for s in SECTIONS
        ),
        summary_md="测试摘要",
    )
    verdict = review.review_daily(morning.ctx, original)
    assert verdict["rank_conflicts"] == [{"code": "BRK.B.US", "stated": 5, "expected": 2}]
    assert all(c["status"] == "pass" for c in verdict["checks"])
    assert verdict["status"] == "held" and not kimi_review.approved(verdict)
    for line in ("BRK.B.US 榜单排名第2", "PLTR.US 榜单排名第5", "BRK.B.US 行业排名第5",
                 "AAPL.US 和 BRK.B.US 榜单排名第5"):
        assert not review.rank_conflicts(morning.ctx, [("watchlist_lens", "", line)])
