import json
from copy import deepcopy
from datetime import date
from types import SimpleNamespace

import pytest

from app.api.v1.digest import _preview, _reader_snapshot
from app.services.digest import correction as edit
from app.services.digest.generator import DigestResult
from app.services.digest.prompts import SECTIONS


def decision(issue=True):
    keys = [s.key for s in SECTIONS] + ["summary"]
    checks = [
        {"key": key, "status": "pass", "quote": "公开材料", "reason": "有对应的原文"}
        for key in keys
    ]
    third = deepcopy(checks)
    if issue:
        third[-1].update(status="unknown", reason="把假设误作已经发生的事件")
    status = "held" if issue else "passed"
    return {
        "status": status,
        "dual_status": "passed",
        "checks": checks,
        "total": 7,
        "third": {"model": "kimi-k3.1-pro", "status": status, "checks": third},
    }


@pytest.fixture
def daily(monkeypatch):
    monkeypatch.setenv("REPORT_CORRECTION_ENABLED", "1")
    monkeypatch.setenv("REPORT_KIMI_ENABLED", "1")
    monkeypatch.setattr(edit.trial, "request_kind", lambda: "digest")
    monkeypatch.setattr(edit.trial, "preflight_blocked", lambda: False)
    calls = []

    def once(key, v, nx, ex):
        assert nx and ex > 86400
        if key in calls:
            return False
        calls.append(key)
        return True

    monkeypatch.setattr(edit, "get_redis_client", lambda: SimpleNamespace(set=once))
    monkeypatch.setattr(
        edit.public_tools,
        "digest_critique",
        lambda *args: json.dumps({"summary": "删除缺少证据的描述"}),
    )

    def rewrite(kind, system, data, models):
        assert kind == "report_edit" and list(data["项目"]) == ["summary"]
        models[kind] = "MiniMax-M4"
        return {"summary": {"1": "若未来收益率继续上行，需观察估值可能面临的压力。"}}

    monkeypatch.setattr(edit.review, "_call", rewrite)
    monkeypatch.setattr(edit.review, "review_daily", lambda ctx, new: decision(False))
    result = DigestResult(
        "晨报",
        "\n\n".join(f"## {s.title}\n\n" + ("公开材料。" * 100) for s in SECTIONS),
        "收益率继续上行，估值已经受到明显的压制。",
        "success",
        sections=[{"key": s.key} for s in SECTIONS],
    )
    return SimpleNamespace(report_date=date(2026, 12, 29)), result, {"review": decision()}


def test_only_approved_revision_adopted_once(daily):
    ctx, original, meta = daily
    revised = edit.revise_daily(*daily)
    assert revised.content_md == original.content_md and revised.summary_md.startswith("若")
    assert meta["correction"]["editor"] == "MiniMax-M4"
    assert meta["correction"]["original_summary"] == original.summary_md
    assert meta["correction"]["glm"]["used"] and meta["correction"]["status"] == "adopted"
    assert edit.kimi_review.approved(meta["review"])
    assert edit.revise_daily(ctx, original, {"review": decision()}) is original
    public = _reader_snapshot(SimpleNamespace(data_snapshot_json=meta))
    assert set(public["correction"]) == {"items", "status", "glm_used"}


def test_glm_paused_and_second_dispute_never_release_or_repeat(daily, monkeypatch):
    monkeypatch.setattr(edit.public_tools, "digest_critique", lambda *a: None)
    monkeypatch.setattr(edit.review, "review_daily", lambda *a: decision())
    ctx, original, meta = daily
    assert edit.revise_daily(*daily) is original
    assert meta["correction"]["status"] == "held" and not meta["correction"]["glm"]["used"]
    assert not edit.kimi_review.approved(meta["review"])
    digest = SimpleNamespace(data_snapshot_json=meta, summary_md=original.summary_md)
    assert original.summary_md not in _preview(digest)
    assert "candidate_summary" not in str(_reader_snapshot(digest))


@pytest.mark.parametrize(
    "value",
    [
        "",
        "伪造的利率大涨100%对市场施加明显压力，仍在持续中。",
        "## 假标题\n段落长度符合要求但破坏了其他章节的内容格式。",
    ],
)
def test_malformed_changes_do_not_replace_original(daily, value):
    _, result, meta = daily
    bodies, tasks = edit._items(result, meta["review"])
    with pytest.raises(ValueError):
        edit._edit(result, bodies, tasks, {"summary": {"1": value}})


def test_incomplete_third_review_does_not_trigger_editor(daily):
    _, original, meta = daily
    meta["review"]["third"]["status"] = "pending"
    assert edit.revise_daily(*daily) is original
    assert "correction" not in meta


def test_bad_number_records_only_validated_coordinates(daily, monkeypatch):
    ctx, original, meta = daily

    def added_number(kind, system, data, models):
        models[kind] = "MiniMax-M4"
        return {"summary": {"1": "不可信的新增预测：收益率将达到79%，但现有材料无法证实。"}}

    monkeypatch.setattr(edit.review, "_call", added_number)
    assert edit.revise_daily(ctx, original, meta) is original
    r = meta["correction"]
    assert r["status"] == "rejected"
    assert r["rejection"] == {"reason": "numbers", "section": "summary", "paragraph": "1"}
    assert "79%" not in str(r)
    assert "rejection" not in str(_reader_snapshot(SimpleNamespace(data_snapshot_json=meta)))


def test_numeric_integrity_keeps_sign_format_and_count():
    old = edit._numbers("−1.5%，+3.2％，1,000。")
    for bad in ("+1.5%", "3.2％", "1000", "−1.5%、−1.5%", "−1.5"):
        assert edit._numbers(bad) - old
    assert not edit._numbers("−1.5%，1,000。") - old


def test_critic_observes_shared_cooldown(monkeypatch):
    tools = edit.public_tools
    monkeypatch.setenv("REPORT_GLM_FREE", "1")
    monkeypatch.setenv("GLM_BASE_URL", tools.BASE)
    monkeypatch.setenv("GLM_API_KEY", "unused")
    monkeypatch.setattr(tools, "get_redis_client", lambda: SimpleNamespace(pttl=lambda k: 125001))
    receipt = {}
    assert tools.digest_critique("system", "prompt", receipt) is None
    assert receipt == {"result": "cooldown", "cooldown": 126}
