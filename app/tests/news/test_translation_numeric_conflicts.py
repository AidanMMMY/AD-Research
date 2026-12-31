"""Offline numeric vetoes, including the automatic repair path."""

import json
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from sqlalchemy.orm import sessionmaker

from app.services.news import batch_translation as bt
from app.services.news.translation_numbers import equivalent


@pytest.mark.parametrize(
    ("source", "translation"),
    [
        ("النفط +٣٫٥٪", "油价变化"),
        ("النفط +٣٫٥٪", "油价-٣٫٥٪"),
        ("النفط +٣٫٥٪", "油价+٣٫٨٪"),
        ("النفط +٣٫٥٪", "油价+٣٫٥‰"),
        ("النفط +٣٫٥٪", "油价+٣٬٥٪"),
        ("نرخ ۱۲٪", "利率۱۲٪，新增۱۲٪"),
        ("निवेश २०", "投资२००"),
        ("Oil -3%", "油价-3%，另有۸人"),
        ("Oil -3%", "油价上涨-3%"),
        ("Oil +3%", "油价下降＋３％"),
        ("Revenue USD 1 billion", "收入1百万美元"),
        ("Revenue USD 1 billion", "收入1美元"),
        ("Revenue USD 0 billion", "收入0亿美元"),
        ("Revenue US$1 billion", "收入€1 billion"),
        ("Revenue EUR 4 million", "收入4百万美元"),
        ("Revenue $125", "收入€125"),
        ("Revenue GBP 1,200", "收入1,200日元"),
        ("Revenue JPY 12", "收入12人民币"),
    ],
)
def test_conflict_stays_blocked_on_first_pass_and_recovery(source, translation):
    assert bt._rejection(source, translation) == "numbers"
    assert equivalent(source, translation, "en", bt._rejection) is None


@pytest.mark.parametrize(
    ("source", "translation"),
    [
        ("النفط +٣٫٥٪", "油价+٣٫٥٪"),
        ("نرخ ۱۲٪", "利率۱۲٪"),
        ("निवेश २०", "投资२०"),
        ("Oil -3%", "油价变动-3%"),
        ("Revenue USD 1 billion", "收入1十亿美元"),
        ("Revenue EUR 4 million", "收入4百万欧元"),
        ("Revenue US$1 billion", "收入US$1 billion"),
        ("Revenue GBP 1,200", "收入1,200英镑"),
        ("Revenue JPY 12", "收入12日元"),
    ],
)
def test_unchanged_literal_still_accepted(source, translation):
    assert bt.valid(source, translation)


@pytest.mark.parametrize(
    ("source", "translation"),
    [
        ("Sales -3%", "销售额下降3%，另有۸人"),
        ("Sales -3%", "销售额下降3%以下"),
        ("Sales -3%", "销售额下降3%左右"),
        ("Sales -3%", "销售额下降3%～"),
        ("Sales about -3%", "销售额下降3%"),
        ("Q3 revenue", "第三季度收入为٣"),
        ("Revenue USD 1.2 billion", "收入约12亿美元"),
        ("Revenue USD 1.2 billion", "收入12亿美元以上"),
    ],
)
def test_ambiguous_recovery_is_not_equivalent(source, translation):
    assert bt._rejection(source, translation) == "numbers"
    assert equivalent(source, translation, "en", bt._rejection) is None


def test_protected_amount_with_wrong_unit_cannot_be_saved(db_session, monkeypatch):
    now = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)
    for i in (1, 2):
        db_session.add(
            bt.N(
                id=i,
                title="Revenue USD 1 billion",
                language="en",
                source="wire",
                source_id=str(i),
                url_hash=str(i),
                url="https://example.org",
                published_at=now,
                fetched_at=now,
            )
        )
    db_session.commit()
    monkeypatch.setattr(bt, "SessionLocal", sessionmaker(bind=db_session.get_bind()))
    monkeypatch.setattr(bt, "enabled", lambda: True)
    monkeypatch.setattr(bt, "redis_lock", lambda *a, **kw: nullcontext(True))
    cache = Mock()
    cache.mget.return_value = [None] * 2
    monkeypatch.setattr(bt, "get_redis_client", lambda: cache)
    monkeypatch.setattr(bt.trial, "request_kind", lambda: "news_translate")
    monkeypatch.setattr(bt.trial, "preflight_blocked", lambda: False)
    monkeypatch.setattr(bt.trial, "record_output", Mock())
    monkeypatch.setattr(bt, "desk", Mock(working=lambda *args: nullcontext()))
    provider = Mock(is_available=True)
    provider.complete.return_value = json.dumps({"t1": "收入⟦1⟧百万美元", "t2": "收入⟦1⟧十亿美元"})
    monkeypatch.setattr(bt, "MiniMaxProvider", lambda **kw: provider)
    monkeypatch.setattr(bt.recovery, "active", lambda: True)
    calls = Mock(side_effect=[{"t1": "收入1百万美元"}, {}])
    monkeypatch.setattr(bt.recovery, "_call", calls)
    result = bt.run_batch()
    provider.complete.assert_called_once()
    assert calls.call_args_list[0].args[1] == {"t1": "Revenue USD 1 billion"}
    assert result["rejected_numbers"] == result["recovery_guarded"] == 1
    assert result["titles"] == result["written"] == 1
    assert db_session.get(bt.N, 1).title_zh is None
    assert db_session.get(bt.N, 2).title_zh == "收入1十亿美元"
