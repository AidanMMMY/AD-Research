"""Only recover intact, submitted wrappers with demonstrably unchanged literals."""

import json
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from sqlalchemy.orm import sessionmaker

from app.services.news import batch_translation as bt
from app.services.news.translation_numbers import equivalent, exact_spacing


def check(raw, answer):
    marked = bt._protect({"t1": raw})["t1"]
    return exact_spacing(raw, marked, answer, "en", bt._rejection)


@pytest.mark.parametrize(
    ("raw", "answer", "clean"),
    [
        ("Oil +3.5%", "油价⟦+ 3.5%⟧", "油价+3.5%"),
        ("Oil -3.5%", "油价⟦-\u202f3.5 %⟧", "油价-3.5%"),
        ("Oil −3.50%", "油价⟦− 3.50%⟧", "油价−3.50%"),
        ("Bill $1,250", "账单⟦$\u00a01,250⟧", "账单$1,250"),
        ("Cost +€1,250", "成本⟦+ €\u20091,250⟧", "成本+€1,250"),
        ("Margin 3‰", "利润率⟦3\u202f‰⟧", "利润率3‰"),
        ("Oil 3%, gold 3%", "油价⟦3　%⟧，金价⟦3%⟧", "油价3%，金价3%"),
        ("Oil +3% on 2026-12-31", "油价⟦+ 3%⟧ 日期⟦2026-12-31⟧", "油价+3% 日期2026-12-31"),
    ],
)
def test_intact_same_value(raw, answer, clean):
    assert bt._unprotect(bt._protect({"t1": raw})["t1"], answer) is None
    assert equivalent(raw, answer, "en", bt._rejection) is None
    assert check(raw, answer) == (clean, "spacing")


@pytest.mark.parametrize(
    "bad",
    [
        "油价⟦+ 35%⟧",
        "油价⟦+ 3.50%⟧",
        "油价⟦+ 3,5%⟧",
        "油价⟦+ 3. 5%⟧",
        "油价⟦+ 3.5‰⟧",
        "油价⟦- 3.5%⟧",
        "油价下跌⟦+ 3.5%⟧",
        "油价⟦+   3.5%⟧",
        "油价⟦+\n3.5%⟧",
        "油价⟦+\u200b3.5%⟧",
        "油价⟦+ 3.5%⟧以下",
        "油价⟦+ 3.5%⟧上下",
        "油价⟦+ 3.5%⟧％",
        "油价−⟦+ 3.5%⟧",
        "油价未上涨⟦+ 3.5%⟧",
        "油价⟦+ 3.5%⟧、新增1",
        "油价⟦+ 3.5%⟧、新增۳",
        "油价⟦+ 3.5%⟧⟦+ 3.5%⟧",
        "油价⟦+ 3.5%",
        "油价⟦+ 3.5%⟧<b>广告</b>",
        "油价⟦+ 3.5%⟧ https://example.org",
        "Oil ⟦+ 3.5%⟧",
    ],
)
def test_ambiguous_or_changed_stays_blocked(bad):
    assert check("Oil +3.5%", bad) is None


@pytest.mark.parametrize(
    ("raw", "answer"),
    [
        ("Bill $1,250", "账单⟦€ 1,250⟧"),
        ("Bill $1,250", "账单⟦$ 1250⟧"),
        ("Bill $1,250", "账单⟦$ 1,250⟧万"),
        ("Bill +$120", "账单⟦+ $ 1 20⟧"),
        ("Oil +3%, gold -5%", "金价⟦- 5%⟧，油价⟦+ 3%⟧"),
        ("Oil +3%, gold -5%", "油价⟦+ 3%⟧，金价-5%"),
        ("Oil +3%, gold -5%", "油价⟦+ 3%⟧，金价⟦- 5⟧%"),
    ],
)
def test_no_implicit_unit_or_scope_change(raw, answer):
    assert check(raw, answer) is None


def test_only_submitted_low_rank_wrappers_bypass_repair(monkeypatch):
    raw = "Oil +3%"
    answer = "油价⟦+ 3%⟧"
    requests = dict.fromkeys(("b1", "b2", "b3", "b4"), raw)
    submitted = bt._protect(requests)
    del submitted["b4"]
    calls = Mock(side_effect=[{}, {}])
    monkeypatch.setattr(bt.recovery, "_call", calls)
    found, approved, _ = bt.recovery.recover(
        requests,
        dict.fromkeys(requests, answer),
        list(requests),
        {"b1": ("en", 3), "b2": ("en", 4), "b3": ("en", 5), "b4": ("en", 2)},
        None,
        "und",
        0,
        "primary",
        bt._rejection,
        protected=submitted,
    )
    assert found == {"b1": ("油价+3%", "spacing")} and not approved
    assert calls.call_args_list[0].args[1] == {"b2": raw, "b3": raw, "b4": raw}
    assert not calls.call_args_list[1].args[1]


def test_body_written_without_optional_model_call(db_session, monkeypatch):
    now = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)
    db_session.add(
        bt.N(
            id=1,
            title="Oil",
            title_zh="油价",
            body="Oil +3.5%",
            language="en",
            source="wire",
            source_id="1",
            url_hash="1",
            url="https://example.org",
            published_at=now,
            fetched_at=now,
            importance=2,
        )
    )
    db_session.commit()
    monkeypatch.setattr(bt, "SessionLocal", sessionmaker(bind=db_session.get_bind()))
    monkeypatch.setattr(bt, "enabled", lambda: True)
    monkeypatch.setattr(bt, "redis_lock", lambda *a, **kw: nullcontext(True))
    cache = Mock()
    cache.mget.return_value = [None]
    monkeypatch.setattr(bt, "get_redis_client", lambda: cache)
    monkeypatch.setattr(bt.trial, "request_kind", lambda: "news_translate")
    monkeypatch.setattr(bt.trial, "preflight_blocked", lambda: False)
    monkeypatch.setattr(bt.trial, "record_output", Mock())
    monkeypatch.setattr(bt, "desk", Mock(working=lambda *args: nullcontext()))
    provider = Mock(is_available=True)
    provider.complete.return_value = json.dumps({"b1": "油价⟦+ 3.5%⟧"})
    monkeypatch.setattr(bt, "MiniMaxProvider", lambda **kw: provider)
    monkeypatch.setattr(bt.recovery, "active", lambda: True)
    optional = Mock()
    monkeypatch.setattr(bt.recovery, "MiniMaxProvider", optional)
    result = bt.run_batch()
    provider.complete.assert_called_once()
    optional.assert_not_called()
    assert result["first_numeric_rejected"] == result["bodies"] == 1
    assert result["spacing_saved"] == result["format_saved"] == 1
    assert result["repair_calls"] == result["verify_calls"] == 0
    assert result["fields_rejected"] == result["first_bodies"] == 0
    assert db_session.get(bt.N, 1).translated_zh == "油价+3.5%"
    assert "油价" not in str(result)
