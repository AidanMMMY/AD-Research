"""Numeric formatting fixtures. Do not replace, infer or reorder numeric text."""

import pytest

from app.services.news import batch_translation as bt

SOURCE = "Oil -3.5%, sales +$1,250 on 2026-12-30, oil -3.5%"
ANSWER = "油价⟦ -3.5% ⟧，⟦　2026-12-30⟧销售⟦+$1,250\u00a0⟧，油价⟦-3.5%⟧"


def translated(answer):
    marked = bt._protect({"t1": SOURCE})["t1"]
    return bt._unprotect(marked, answer)


def test_wrapper_padding_keeps_exact_visible_literals():
    text = translated(ANSWER)
    assert text == "油价-3.5%，2026-12-30销售+$1,250，油价-3.5%"
    assert bt.valid(SOURCE, text)


@pytest.mark.parametrize(
    "bad",
    [
        ANSWER.replace("-3.5%", "+3.5%", 1),
        ANSWER.replace("-3.5%", "-3.5", 1),
        ANSWER.replace("-3.5%", "-3.5‰", 1),
        ANSWER.replace("-3.5%", "-3.50%", 1),
        ANSWER.replace("-3.5%", "-3,5%", 1),
        ANSWER.replace("+$1,250", "+€1,250"),
        ANSWER.replace("+$1,250", "+$1250"),
        ANSWER.replace("2026-12-30", "2026-12-31"),
        ANSWER.replace("2026-12-30", "2026-12- 30"),
        ANSWER.replace("⟦ -", "⟦\u200b-"),
        ANSWER.replace("⟦ -", "⟦\n-"),
        ANSWER.replace("⟦ -", "⟦   -"),
        ANSWER.replace("⟦ -3.5% ⟧", ""),
        ANSWER + "⟦-3.5%⟧",
        ANSWER + "⟧",
        ANSWER + "新增支出99",
        ANSWER + "<b>广告</b>",
    ],
)
def test_invalid_output_stays_blocked(bad):
    assert not bt.valid(SOURCE, translated(bad))


def test_saved_padding_and_rejection_categories_reach_etl(monkeypatch, db_session):
    import json
    from contextlib import nullcontext
    from datetime import UTC, datetime, timedelta
    from unittest.mock import Mock

    from sqlalchemy.orm import sessionmaker

    from app.core import database
    from app.models.etl import ETLLog
    from app.services.news import scheduler_jobs

    now = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)
    db_session.add_all(
        bt.N(
            id=i,
            title="Price +2%",
            source="wire",
            language="en",
            source_id=str(i),
            url_hash=str(i),
            url="https://example.org",
            published_at=now,
            fetched_at=now,
        )
        for i in (1, 2, 3)
    )
    db_session.commit()
    for module in (bt, database):
        monkeypatch.setattr(
            module, "SessionLocal", sessionmaker(bind=db_session.get_bind())
        )
    cache = Mock()
    cache.mget.return_value = [None] * 3
    monkeypatch.setattr(bt, "get_redis_client", lambda: cache)
    monkeypatch.setattr(bt, "redis_lock", lambda *a, **kw: nullcontext(True))
    monkeypatch.setattr(bt, "enabled", lambda: True)
    monkeypatch.setattr(bt.trial, "request_kind", lambda: "news_translate")
    monkeypatch.setattr(bt.trial, "preflight_blocked", lambda: False)
    monkeypatch.setattr(bt.trial, "record_output", Mock())
    monkeypatch.setattr(bt, "desk", Mock(working=lambda *args: nullcontext()))
    provider = Mock(is_available=True)
    provider.complete.return_value = json.dumps(
        {"t1": "价格⟦ +2% ⟧", "t2": "价格⟦ -2% ⟧", "t3": "价格+2%再加3"}
    )
    monkeypatch.setattr(bt, "MiniMaxProvider", lambda **kw: provider)
    scheduler_jobs._record_etl("news_translate_multilingual_1m")(bt.run_batch)()
    provider.complete.assert_called_once()
    assert db_session.get(bt.N, 1).title_zh == "价格+2%"
    assert db_session.get(bt.N, 2).title_zh is None
    assert db_session.get(bt.N, 3).title_zh is None
    log = db_session.query(ETLLog).one()
    assert log.status == "partial" and log.records_count == 1
    metrics = log.extra_data
    assert metrics["wrapper_number_errors"] == metrics["token_number_errors"] == 1
    assert metrics["padded_number_writes"] == 1 and metrics["rejected_numbers"] == 2
    assert "价格" not in str(metrics)


def test_chinese_clause_boundary_is_not_decimal_or_grouping():
    assert bt.valid("Count 6 in 2026", "数量6，2026年")
    assert bt.valid("Count 6 then 120", "数量6，120个")
    assert not bt.valid("Count 6,120", "数量6，120个")
    assert not bt.valid("Price 6,12", "价格6，12元")


@pytest.mark.parametrize(
    "literal",
    ["+$1,250", "+€1,250", "+$1250", "$1,250", "+$1,250额外20", "", "⟦+$1,250"],
)
def test_missing_pair_only_if_exact_unwrapped_literal_and_count(literal):
    answer = ANSWER.replace("⟦+$1,250\u00a0⟧", literal)
    assert bt.valid(SOURCE, translated(answer)) == (literal == "+$1,250")
