"""Synthetic materials. No external generation, news ingestion or notifications."""

import json
import time
from unittest.mock import Mock

import pytest

from app.services.llm import minimax_provider as mp
from app.services.news import batch_translation as bt
from app.services.news import translation_recovery as rec
from app.services.news.translation_numbers import equivalent, strict_match


@pytest.mark.parametrize(
    ("raw", "value", "kind"),
    [
        ("Sales -3%", "销售额下降3%", "semantic"),
        ("Sales +3%", "销售额增长3%", "semantic"),
        ("Q3 revenue", "第三季度营收", "semantic"),
        ("Revenue US$1.2 billion", "营收12亿美元", "semantic"),
        ("Revenue USD 7 million", "收入700万美元", "semantic"),
        ("Count 1,200", "数量⟦1200⟧", "format"),
        ("Price +5%", "价格⟦+5⟧%", "format"),
        ("Price -5%", "价格⟦－５％⟧", "format"),
    ],
)
def test_proven_equivalence(raw, value, kind):
    clean, proof = equivalent(raw, value, "en", bt._rejection)
    assert proof == kind and "⟦" not in clean


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ("Sales -3%", "销售额3%"),
        ("Sales -3%", "销售额增长3%"),
        ("Sales -3%", "销售额下降30%"),
        ("Sales -3%", "销售额下降3‰"),
        ("Sales -3%", "销售额未下降3%"),
        ("Sales -3%", "销售额下降至3%"),
        ("Sales -3%", "销售额下降3个百分点"),
        ("Sales -3%", "销售额下降3%另有8人"),
        ("Cash -3%, net +5%", "净利润下降3%，现金增长5%"),
        ("Q3 revenue", "第二季度收入"),
        ("Q3 revenue", "第三季度收入上升20%"),
        ("Revenue USD 1.2 billion", "收入1.2亿美元"),
        ("Revenue USD 1.2 billion", "收入12亿欧元"),
        ("Revenue $1.2 billion", "收入12亿美元"),
        ("Paid +$1,250", "支出⟦+€1250⟧"),
        ("Paid +$1,250", "支出⟦+$1250⟧万"),
        ("Higher +5%", "增长⟦5⟧%"),
        ("Sales -3%", "销售额下降3% https://example.org"),
        ("3 people", "⟦3⟧ people"),
        ("Count 1,200", "数量1，200"),
        ("Count 1,200", "数量⟦1200"),
        ("Count 1,200", "数量12,00"),
    ],
)
def test_do_not_invent_meaning(raw, value):
    assert equivalent(raw, value, "en", bt._rejection) is None


def test_ambiguous_locales():
    assert equivalent("PIB 1,200", "总值⟦1200⟧", "fr", bt._rejection) is None
    assert not strict_match("USD 20 million", "利润20亿元", "en")


@pytest.fixture
def setup(monkeypatch, _isolated_test_redis):
    if _isolated_test_redis is None:
        pytest.skip("needs isolated Redis")
    monkeypatch.setenv("NEWS_TRANSLATION_RECOVERY", "1")
    for func, answer in (
        ("workflows", True),
        ("request_kind", "news_translate"),
        ("preflight_blocked", False),
        ("deferred", False),
    ):
        monkeypatch.setattr(bt.trial, func, lambda v=answer: v)
    repair = Mock(model="one", is_available=True)
    verify = Mock(model="two", is_available=True)
    monkeypatch.setattr(
        rec,
        "MiniMaxProvider",
        lambda translation_stage, **kw: repair if translation_stage == "repair" else verify,
    )
    return _isolated_test_redis, repair, verify


def pipeline(setup, raw="Sales -3%", value="销售额30%", rank=4):
    return rec.recover(
        {"b1": raw},
        {"b1": value},
        ["b1"],
        {"b1": ("en", rank)},
        setup[0],
        "und",
        time.monotonic(),
        "one",
        bt._rejection,
    )


def test_only_the_affected_paragraph_and_one_attempt(setup):
    _, repair, verify = setup
    repair.complete.return_value = '{"b1":"销售额变动-3%"}'
    verify.complete.return_value = '{"b1":true}'
    args = ("Oil stable.\nSales -3%", "油价稳定。\n销售额30%")
    good, approved, counts = pipeline(setup, *args)
    assert good == {"b1": ("油价稳定。\n销售额变动-3%", "repair")}
    assert approved == {"b1"} and counts["verify_pass"] == 1
    assert json.loads(repair.complete.call_args.args[0]) == {"b1": "Sales -3%"}
    assert json.loads(verify.complete.call_args.args[0])["b1"]["original"] == args[0]
    assert not pipeline(setup, *args)[0]
    repair.complete.assert_called_once()
    verify.complete.assert_called_once()


@pytest.mark.parametrize(
    "vote", ['{"b1":false}', '{"b1":"true"}', "{}", '{"b1":false,"b1":true}', "bad"]
)
def test_veto_or_invalid_response_never_overrides_quality(setup, vote):
    _, repair, verify = setup
    verify.complete.return_value = vote
    assert not pipeline(setup, value="销售额下降3%")[0]
    repair.complete.assert_not_called()
    verify.complete.assert_called_once()


def test_changed_number_cannot_be_overridden(setup):
    _, repair, verify = setup
    repair.complete.return_value = '{"b1":"销售额变动-30%"}'
    assert not pipeline(setup)[0]
    verify.complete.assert_not_called()


def test_busy_or_cooldown_does_not_generate(setup, monkeypatch):
    _, repair, verify = setup
    monkeypatch.setattr(bt.trial, "deferred", lambda: True)
    assert not pipeline(setup)[0]
    assert not pipeline(setup, value="销售额下降3%")[0]
    repair.complete.assert_not_called()
    verify.complete.assert_not_called()


def test_same_model_is_not_independent(setup):
    setup[2].model = "one"
    assert not pipeline(setup, value="销售额下降3%")[0]
    setup[2].complete.assert_not_called()


def test_model_route_is_limited_to_existing_subscription(setup, monkeypatch):
    monkeypatch.setenv("MINIMAX_SUBSCRIPTION_NEWS_TRANSLATE_MODEL", "MiniMax-M3.1-Flash")
    monkeypatch.setenv("MINIMAX_SUBSCRIPTION_NEWS_TRANSLATE_KO_MODEL", "DeepSeek-Flash")
    for language in ("ko", "und"):
        primary = mp.subscription_model(language)
        assert mp._translation_route(language, "repair") == primary
        assert mp._translation_route(language, "verify") != primary
    monkeypatch.setattr(bt.trial, "request_kind", lambda: "chat")
    with pytest.raises(bt.trial.TrialPaused):
        mp._translation_route("und", "verify")


def test_busy_review_preserves_unrelated_successes(setup):
    _, repair, verify = setup
    repair.complete.side_effect = bt.trial.TrialPaused("pause")
    assert not pipeline(setup)[0]
    verify.complete.assert_not_called()
    assert pipeline(setup, value="销售额下降3%", rank=2)[0]["b1"][1] == "semantic"


def test_unaligned_long_or_unrelated_text_never_retried(setup):
    _, repair, verify = setup
    assert not pipeline(setup, raw="x" * 1500 + " -3%")[0]
    assert not pipeline(setup, raw="Costs -3%\nPay +3%", value="一段译文，数字错位")[0]
    repair.complete.assert_not_called()
    verify.complete.assert_not_called()


def test_html_and_wrong_currency_stay_out_after_repair(setup):
    _, repair, verify = setup
    repair.complete.return_value = '{"b1":"营收€300"}'
    assert not pipeline(setup, raw="Revenue $300", value="利润20")[0]
    verify.complete.assert_not_called()
