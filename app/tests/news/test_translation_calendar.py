"""Calendar provenance, paragraph boundaries, and no additional model budget."""

import json
import time
from collections import Counter
from datetime import datetime
from unittest.mock import Mock

import pytest

from app.services.news import batch_translation as bt
from app.services.news import translation_recovery as rec
from app.services.news.translation_calendar import calendar_proof
from app.tests.news.test_translation_deferral import _queue, _story


@pytest.mark.parametrize(
    "source,answer,lang",
    [
        ("Trading ends Jan 1", "交易于1月1日结束", "en"),
        ("Jan. 1, 2027: trading", "⟦2027⟧年1月⟦1⟧日交易", "en"),
        ("As of 31 December 2026", "截至2026年12月31日", "en"),
        ("On June 2 sales +3%", "6月2日销售额+3%", "en"),
        ("Bourse du 1er janvier 2027", "2027年1月1日股市", "fr"),
        ("Indices du 29 février 2024", "2024年2月29日股指", "fr"),
        ("Sales 2 on Jan 1\n\nOil +3%", "销售2笔，时间1月1日\n油价+3%", "en"),
        ("Jan 1 and Feb 1", "1月1日和2月1日", "en"),
    ],
)
def test_calendar_proof(source, answer, lang):
    assert not bt.valid(source, bt._unprotect(bt._protect({"b": source}).get("b"), answer))
    assert calendar_proof(source, answer, lang, bt._rejection) == (
        answer.replace("⟦", "").replace("⟧", ""),
        "calendar",
    )


@pytest.mark.parametrize(
    "source,answer",
    [
        ("Trading was halted Jan 1", "1月1日"),
        ("Jan 1", "2月1日"),
        ("Jan 1", "1月2日"),
        ("Jan 1", "2027年1月1日"),
        ("Jan 1", "明年1月1日"),
        ("Jan 1", "1月1日另有2笔"),
        ("Jan 1", "1月1日和1月1日"),
        ("Jan 1", "1月1日⟦"),
        ("Jan 1", "1月1日 <b>广告</b>"),
        ("Jan 1", "1月1日 https://example.com"),
        ("Jan 1 2027", "1月1日"),
        ("Jan 1, 2027", "2026年1月1日"),
        ("Feb 29, 2027", "2027年2月29日"),
        ("June 31", "6月31日"),
        ("December 3.7%", "12月3日.7%"),
        ("December 3%", "12月3日"),
        ("December 3 million", "12月3日"),
        ("June 1-2", "6月1日-2"),
        ("Jan 1 and Feb 1", "2月1日和1月1日"),
        ("Jan 1 sales +3%", "1月1日销售额下降3%"),
        ("Jan 1 sales +3%", "1月1日销售额-3%"),
        ("Jan 1 sales +3%", "1月1日销售额+30%"),
        ("Jan 1 sales +3%", "1月1日销售额+3‰"),
        ("Jan 1 sales +3%", "销售额+3%，时间1月1日"),
        ("Jan 1 sales USD 3 million", "1月1日收入3亿美元"),
        ("Jan 1 sales $3", "1月1日收入€3"),
        ("Jan 1 sales 2\nOil +3%", "1月1日销售+3%\n油价2"),
        ("Jan 1 sales 2\nOil +3%", "1月1日销售2，油价+3%"),
        ("Jan 1 sales 2", "1月1日销售2亿"),
        ("January 1", "1月1日多出٣人"),
        ("1/2/2026", "2026年1月2日"),
    ],
)
def test_ambiguous_or_inconsistent(source, answer):
    assert calendar_proof(source, answer, "en", bt._rejection) is None


def test_actual_batch_writes_only_validated_fields(db_session, monkeypatch, _isolated_test_redis):
    if _isolated_test_redis is None:
        pytest.skip("needs isolated Redis")
    now = datetime(2027, 1, 1, 1, 4)
    provider = _queue(db_session, monkeypatch, _isolated_test_redis, now)
    provider.model = "first"
    monkeypatch.setattr(bt.trial, "workflows", lambda: True)
    monkeypatch.setattr(bt.trial, "deferred", lambda: False)
    monkeypatch.setenv("NEWS_TRANSLATION_RECOVERY", "1")
    stories = [
        ("On Jan 1 sales +3%", "1月⟦1⟧日销售额⟦+3%⟧"),
        ("Oil +5%\n\nSales -3%", "油价⟦+5%⟧\n销售额⟦30%⟧"),
        ("Jan 1\nJan 2", "1月2日"),
        ("\n".join(["Oil +5%", "Sales -3%"] * 3), "\n".join(["油价50%", "销售额30%"] * 3)),
        ("a" * 1500 + " -3%", "价格300%"),
    ]
    for i, (raw, _) in enumerate(stories, 1):
        db_session.add(_story(i, now, title_zh="新闻", full_content=raw))
    db_session.commit()
    provider.complete.return_value = json.dumps({f"b{i}": v for i, (_, v) in enumerate(stories, 1)})
    edit = Mock(model="first", is_available=True)
    edit.complete.return_value = json.dumps({"b2": "销售额变动-3%"})
    monkeypatch.setattr(rec, "MiniMaxProvider", lambda **kw: edit)
    result = bt.run_batch()
    assert json.loads(edit.complete.call_args.args[0]) == {"b2": "Sales -3%"}
    assert result["calendar_saved"] == result["repair_saved"] == result["paragraph_saved"] == 1
    assert result["first_numeric_rejected"] == 5
    assert result["calendar_conflicts"] == 1
    assert result["bodies"] == result["recovery_bodies"] == 2
    assert result["rejected_numbers"] == result["recovery_deferred"] == 3
    assert result["defer_alignment"] == result["defer_size"] == result["defer_multiple"] == 1
    assert sum(result[k] for k in rec.METRICS if k.startswith("numeric_")) == 5
    assert db_session.get(bt.N, 1).translated_zh == "1月1日销售额+3%"
    assert db_session.get(bt.N, 2).translated_zh == "油价+5%\n销售额变动-3%"
    for i in (3, 4, 5):
        assert db_session.get(bt.N, i).translated_zh is None
    assert "销售额" not in str(result)


def test_important_date_needs_independent_vote(monkeypatch):
    calls = Mock(side_effect=[{}, {"t1": False}])
    monkeypatch.setattr(rec, "_call", calls)
    found, approved, stats = rec.recover(
        {"t1": "Jan 1"},
        {"t1": "1月1日"},
        ["t1"],
        {"t1": ("en", 4)},
        None,
        "und",
        time.monotonic(),
        "first",
        bt._rejection,
    )
    assert not found and not approved and stats["verify_veto"] == 1
    assert calls.call_args_list[1].args[1]["t1"]["original"] == "Jan 1"


def test_defer_repeat_and_budget(monkeypatch):
    monkeypatch.setattr(bt.trial, "preflight_blocked", lambda: False)
    monkeypatch.setattr(bt.trial, "deferred", lambda: False)
    provider = Mock(model="first", is_available=True)
    monkeypatch.setattr(rec, "MiniMaxProvider", lambda **kw: provider)
    state = Mock()
    state.set.return_value = False
    stats = Counter()
    assert not rec._call(
        "repair", {"t1": "Jan 1", "b2": "x" * 1400}, state, "und", stats, time.monotonic(), "first"
    )
    assert stats["recovery_deferred"] == 2 and stats["defer_repeat"] == stats["defer_budget"] == 1
    provider.complete.assert_not_called()
