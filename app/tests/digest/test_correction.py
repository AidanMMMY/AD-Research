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
    monkeypatch.setattr(edit, "_guard", lambda *_: lambda: None)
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


def test_compact_editor_keeps_indices_and_full_original(daily, monkeypatch):
    _, issue, meta = daily
    key = "watchlist_lens"
    title = next(s.title for s in SECTIONS if s.key == key)
    lines = ["原来的范围说明。", "发布于11:26，晚于收盘。", "排名第11。", "排名第13。", "保留原句。" * 50]
    issue.content_md = issue.content_md.replace(
        f"## {title}\n\n" + "公开材料。" * 100, f"## {title}\n\n" + "\n\n".join(lines)
    )
    meta["review"]["checks"][4].update(status="conflict", reason="11:26并非晚于收盘，排名11、13不符合前三。")
    bodies, tasks = edit._items(issue, meta["review"])
    focus = edit._focus(tasks)
    assert list(focus[key]["原段落"]) == ["2", "3", "4"]
    changes = {key: {"2": "发布于11:26。", "3": "", "4": ""}, "summary": {"1": "若收益率继续上升，未来估值承压与否仍须核实。"}}

    def patch(kind, system, data, models):
        assert data["项目"] == focus
        models[kind] = "MiniMax-M4"
        return changes

    monkeypatch.setattr(edit.review, "_call", patch)
    new = edit._edit_once(issue, bodies, tasks, focus, {}, {})
    assert "\n\n".join([lines[0], "发布于11:26。", lines[-1]]) in new.content_md
    assert "晚于收盘" in issue.content_md
    changes[key]["1"] = "不可修改范围"
    with pytest.raises(edit.PatchError, match="out_of_scope"):
        edit._edit_once(issue, bodies, tasks, focus, {}, {})


@pytest.mark.parametrize("exc,code", [(edit.trial.OutputTruncated, "output_length"),
                                      (edit.review.DuplicateReviewKey, "invalid_json")])
def test_no_replay_on_unusable_m4(daily, monkeypatch, exc, code):
    calls = []

    def fail(*args):
        calls.append(1)
        raise exc("no private data")

    monkeypatch.setattr(edit.review, "_call", fail)
    ctx, old, meta = daily
    assert edit.revise_daily(*daily) is old
    assert meta["correction"]["failure"] == code
    assert edit.revise_daily(ctx, old, {"review": decision()}) is old
    assert calls == [1] and "no private data" not in str(meta)


@pytest.mark.parametrize("outcome", ["pass", "dispute", "incomplete", "missing_third"])
def test_exhausted_editor_can_only_omit_then_submit_all_seven(daily, monkeypatch, outcome):
    calls = []
    ctx, old, meta = daily
    retained = "可核对的年度原件已给出收入和对应期间，后续回款变化须等下一份同口径的披露。"
    old.summary_md = retained + "11:26的消息晚于收盘。"
    meta["review"]["third"]["checks"][-1]["reason"] = "11:26早于当日收盘。"

    def exhausted(kind, system, data, models):
        calls.append("editor")
        models.usage.update(model="MiniMax-M4", finish="length", output=4248, reasoning_output=4247)
        raise edit.trial.OutputTruncated("untrusted")

    def resubmit(context, candidate):
        calls.append("review")
        assert context is ctx and candidate.summary_md == retained
        assert candidate.content_md == old.content_md and len(candidate.sections) == 6
        verdict = decision(outcome == "dispute")
        if outcome == "incomplete":
            verdict["total"] = 6
            verdict["checks"].pop()
            verdict["third"]["checks"].pop()
        elif outcome == "missing_third":
            del verdict["third"]
        return verdict

    monkeypatch.setattr(edit.review, "_call", exhausted)
    monkeypatch.setattr(edit.review, "review_daily", resubmit)
    result = edit.revise_daily(*daily)
    assert calls == ["editor", "review"]
    assert meta["correction"]["method"] == "sentence_omission"
    assert "11:26" in old.summary_md
    assert (result is not old) == (outcome == "pass")
    assert meta["correction"]["status"] == ("adopted" if outcome == "pass" else "held")
    assert "omissions" not in str(_reader_snapshot(SimpleNamespace(data_snapshot_json=meta)))


def test_dispute_deletion_preserves_original_layout_and_unrelated_sentences():
    lead = "- **该证券收盘信息**  \n  "
    tail = "该标的当日的收盘值和上日收盘可以单独验证。板块新闻只提供研究线索。"
    subset = {
        "ranks": {
            "异议": [{"reason": "排名11、13不属于前三"}],
            "原段落": {"1": lead + "评分排名第11。" + tail, "2": lead + "评分排名第13。" + tail},
        },
        "macro": {
            "异议": [{"reason": "104.09未提供环比"}],
            "原段落": {"3": "指数104.09，环比下降。" + tail},
        },
        "summary": {
            "异议": [{"reason": "缺少CPI和GDP的原文"}],
            "原段落": {"1": tail + "中国CPI和GDP增长。"},
        },
    }
    changes, _ = edit.omissions.omit(subset)
    assert changes["ranks"] == {"1": lead + tail, "2": lead + tail}
    assert changes["macro"] == {"3": tail}
    assert changes["summary"] == {"1": tail}


@pytest.mark.parametrize("fragment", [
    "11:26消息。" * 2, "没有出现时间。", "仅11:26有消息。", "11:26消息。因此得出结论。",
    "# 11:26标题。", "**11:26**消息。", "11:26消息。\n", "11:26消息" * 12 + "。",
])
def test_extractive_declines_ambiguous_unsafe_or_large_cuts(fragment):
    tail = "保留的句子与该项争议无关，应当完整保留该句和所有未涉及的段落，不得删改。"
    assert edit.omissions.omit({"a": {
        "异议": [{"reason": "消息时间为11:26"}], "原段落": {"1": fragment + tail}
    }}) is None


@pytest.mark.parametrize("outcome", ["passed", "held", "ambiguous", "disabled", "lease_lost"])
def test_market_recap_numeric_rejection_never_uses_model_text(daily, monkeypatch, outcome):
    ctx, original, meta = daily
    key = "market_recap"
    title = next(s.title for s in SECTIONS if s.key == key)
    retained = "资料仅覆盖部分交易市场，收盘数据和公司经营情况仍须结合对应市场和日期单独核实。"
    disputed = "指数104.09，环比下降。"
    pieces = [retained] * 7 + [retained + disputed]
    if outcome == "ambiguous":
        pieces[0] += disputed
    original.content_md = original.content_md.replace(
        f"## {title}\n\n" + "公开材料。" * 100,
        f"## {title}\n\n" + "\n\n".join(pieces),
    )
    checks = meta["review"]["third"]["checks"]
    checks[-1]["status"] = "pass"
    next(c for c in checks if c["key"] == key).update(
        status="unknown", reason="104.09没有环比依据"
    )
    calls = []

    def bad_edit(kind, system, data, models):
        assert "8" in data["项目"][key]["原段落"]
        calls.append(kind)
        models[kind] = "MiniMax-M4"
        models.usage.update(model=models[kind], finish="stop")
        return {key: {"8":"另一版本的新数字105.21。"}}

    def guard(*args):
        if outcome == "lease_lost" and calls:
            raise edit.PatchError("lease_or_input_changed")

    def resubmit(context, candidate):
        calls.append("full_review")
        assert context is ctx and candidate.content_md == original.content_md.replace(disputed, "")
        return decision(outcome == "held")

    monkeypatch.setenv("DIGEST_NUMERIC_OMISSION", "0" if outcome == "disabled" else "1")
    monkeypatch.setattr(edit, "_guard", lambda *_: guard)
    monkeypatch.setattr(edit.review, "_call", bad_edit)
    monkeypatch.setattr(edit.review, "review_daily", resubmit)
    result = edit.revise_daily(*daily)
    record = meta["correction"]
    assert (result is not original) == (outcome == "passed")
    assert "105.21" not in str(meta) + result.content_md
    if outcome in ("passed", "held"):
        assert calls == ["report_edit", "full_review"]
        assert record["method"] == "sentence_omission"
        assert record["rejection"] == {"section":key,"paragraph":"8","reason":"numbers"}
        assert record["status"] == ("adopted" if outcome == "passed" else "held")
    else:
        assert calls == ["report_edit"] and record["status"] == "rejected"
