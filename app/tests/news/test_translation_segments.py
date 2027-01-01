"""Bounded repair of aligned news paragraphs. Providers are always local doubles."""

import json
import time
from datetime import datetime
from unittest.mock import Mock

import pytest

from app.services.news import batch_translation as bt
from app.services.news import translation_recovery as rec
from app.tests.news.test_translation_deferral import _queue, _story

_RAW = "Sales -3%\nOn Jan 1 oil +5%\n\nPaid $300\nStocks steady."
_FIRST = "销售额30%\n1月⟦1⟧日油价⟦+5%⟧\n\n支付€300\n股市平稳。"
_EDIT = "销售额变动-3%\n支付$300"
_GOOD = "销售额变动-3%\n1月1日油价+5%\n\n支付$300\n股市平稳。"


@pytest.fixture
def models(monkeypatch):
    repair = Mock(model="primary", is_available=True)
    verify = Mock(model="independent", is_available=True)
    repair.complete.return_value = json.dumps({"b1": _EDIT})
    verify.complete.return_value = '{"b1":true}'
    monkeypatch.setenv("NEWS_TRANSLATION_CALENDAR", "1")
    monkeypatch.setattr(bt.trial, "preflight_blocked", lambda: False)
    monkeypatch.setattr(bt.trial, "deferred", lambda: False)
    monkeypatch.setattr(
        rec,
        "MiniMaxProvider",
        lambda translation_stage, **kw: repair if translation_stage == "repair" else verify,
    )
    return repair, verify


def _run(raw=_RAW, first=_FIRST, *, rank=4, cache=None, age=0):
    return rec.recover(
        {"b1": raw},
        {"b1": first},
        ["b1"],
        {"b1": ("en", rank)},
        cache if cache is not None else Mock(),
        "und",
        time.monotonic() - age,
        "primary",
        bt._rejection,
    )


def test_batch_reassembles_all_or_nothing(db_session, monkeypatch, _isolated_test_redis, models):
    if _isolated_test_redis is None:
        pytest.skip("needs isolated Redis")
    now = datetime(2027, 1, 1, 1, 4)
    provider = _queue(db_session, monkeypatch, _isolated_test_redis, now)
    provider.model = "primary"
    monkeypatch.setattr(rec, "active", lambda: True)
    provider.complete.return_value = json.dumps({"b1": _FIRST, "b2": _FIRST})
    for i in (1, 2):
        db_session.add(_story(i, now, title_zh="新闻", full_content=_RAW, importance=4))
    db_session.commit()
    repair, verify = models
    repair.complete.return_value = json.dumps({"b1": _EDIT, "b2": "销售额变动-3%"})
    result = bt.run_batch()
    repair.complete.assert_called_once()
    verify.complete.assert_called_once()
    assert json.loads(repair.complete.call_args.args[0]) == {
        "b1": "Sales -3%\nPaid $300",
        "b2": "Sales -3%\nPaid $300",
    }
    assert json.loads(verify.complete.call_args.args[0]) == {
        "b1": {"original": _RAW, "translation": _GOOD}
    }
    assert result["first_numeric_rejected"] == result["repair_requested"] == 2
    assert result["calendar_segments_kept"] == result["multi_repair_requested"] == 2
    assert result["repair_segments"] == 4
    assert result["multi_repair_validated"] == result["calendar_repair_saved"] == 1
    assert result["multi_repair_saved"] == 1
    assert result["bodies"] == result["repair_saved"] == result["paragraph_saved"] == 1
    assert result["guard_reassembly"] == result["rejected_numbers"] == 1
    assert db_session.get(bt.N, 1).translated_zh == _GOOD
    assert db_session.get(bt.N, 2).translated_zh is None
    assert "销售额" not in str(result)


@pytest.mark.parametrize(
    "edit",
    [
        "销售额变动-3%，支付$300",
        "销售额变动-3%\n支付$300\n其他",
        "销售额变动-3% $300\n已经支付",
        "支付$300\n销售额变动-3%",
        "销售额变动-3%\nPaid $300",
        "销售额变动-3%\n支付€300",
        "销售额变动-3%\n支付$300万",
        "销售额上涨-3%\n支付$300",
        "销售额变动-3%\n支付⟦$300⟧",
        "销售额变动-3%\n支付$300 https://example.org",
        "销售额变动-3%\n支付$300.00",
    ],
)
def test_bad_segment_blocks_the_entire_field(models, edit):
    repair, verify = models
    repair.complete.return_value = json.dumps({"b1": edit})
    found, approved, stats = _run()
    assert not found and not approved
    assert stats["recovery_guarded"] == 1 and not stats["multi_repair_validated"]
    verify.complete.assert_not_called()


def test_veto_and_atomic_dedup(models, _isolated_test_redis):
    if _isolated_test_redis is None:
        pytest.skip("needs isolated Redis")
    repair, verify = models
    verify.complete.return_value = '{"b1":false}'
    found, approved, stats = _run(cache=_isolated_test_redis)
    assert not found and not approved and stats["verify_veto"] == 1
    assert not stats["multi_repair_validated"]
    assert _run(cache=_isolated_test_redis)[2]["defer_repeat"] == 1
    repair.complete.assert_called_once()
    verify.complete.assert_called_once()


@pytest.mark.parametrize(
    "first",
    [
        "销售额30%\n支付€300\n股市平稳。",
        _FIRST.replace("股市平稳。", "Stocks steady."),
        _FIRST.replace("支付€300", "Paid ⟦€300"),
        _FIRST.replace("股市平稳。", "<b>广告</b>"),
    ],
)
def test_alignment_and_other_vetoes_not_retranslated(models, first):
    assert not _run(first=first)[0]
    models[0].complete.assert_not_called()
    models[1].complete.assert_not_called()


def test_clean_calendar_sibling_does_not_consume_a_repair_slot(models):
    raw = "Jan 1\nSales -3%\nStocks steady."
    first = "1月1日\n销售额30%\n股市平稳。"
    models[0].complete.return_value = '{"b1":"销售额变动-3%"}'
    found, _, stats = _run(raw, first, rank=2)
    assert found == {"b1": ("1月1日\n销售额变动-3%\n股市平稳。", "calendar_repair")}
    assert json.loads(models[0].complete.call_args.args[0]) == {"b1": "Sales -3%"}
    assert stats["calendar_segments_kept"] == stats["repair_segments"] == 1
    assert not stats["multi_repair_requested"]


@pytest.mark.parametrize("calendar", ["0", "1"])
def test_date_change_requires_its_own_repair(models, monkeypatch, calendar):
    monkeypatch.setenv("NEWS_TRANSLATION_CALENDAR", calendar)
    raw = "Jan 1\nSales -3%"
    models[0].complete.return_value = '{"b1":"1月1日\\n销售额变动-3%"}'
    found, _, stats = _run(raw, "2月1日\n销售额30%", rank=2)
    assert json.loads(models[0].complete.call_args.args[0]) == {"b1": raw}
    assert not stats["calendar_segments_kept"]
    assert bool(found) == (calendar == "1")


def test_budget_applies_to_complete_groups_without_partial_reservation(models):
    # 2+2 fits. A third pair cannot fit, but the last single line can.
    cache = Mock()
    raw = {**dict.fromkeys(("b1", "b2", "b3"), _RAW), "b4": "Cost $20"}
    answer = {**dict.fromkeys(("b1", "b2", "b3"), _FIRST), "b4": "费用€20"}
    models[0].complete.return_value = json.dumps({"b1": _EDIT, "b2": _EDIT, "b4": "费用$20"})
    found, _, stats = rec.recover(
        raw,
        answer,
        list(raw),
        dict.fromkeys(raw, ("en", 2)),
        cache,
        "und",
        time.monotonic(),
        "primary",
        bt._rejection,
    )
    assert set(found) == {"b1", "b2", "b4"}
    assert stats["defer_budget"] == stats["recovery_deferred"] == stats["repair_calls"] == 1
    assert stats["repair_requested"] == cache.set.call_count == 3
    assert stats["repair_segments"] == 5
    assert stats["multi_repair_validated"] == stats["multi_repair_requested"] == 2


def test_oversize_or_expired_group_never_calls_provider(models):
    large = "a" * 710 + " -3%\n" + "b" * 710 + " $300"
    assert _run(large, "变动30%\n支付€300")[2]["defer_size"] == 1
    assert _run(age=41)[2]["defer_window"] == 1
    models[0].complete.assert_not_called()
    models[1].complete.assert_not_called()


@pytest.mark.parametrize(
    "first",
    ["销量⟦3⟧与⟦4⟧，油价", "销量⟦3⟧与⟦4⟧\n油价", "Sales ⟦3⟧\n油价⟦4⟧"],
)
def test_direct_format_proof_cannot_hide_merged_or_shifted_content(models, first):
    found, _, _ = _run("Sales 3\nOil 4", first, rank=2)
    assert not found
