import json
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

from sqlalchemy.orm import sessionmaker

from app.data.providers.sec_edgar_provider import SecEdgarProvider
from app.services.digest import indirect, review
from app.services.news import batch_translation as bt


def test_facts_use_units_and_keep_filing_identity():
    observation = {"accn": "sample", "form": "10-Q", "val": 42, "end": "2026-06-30"}
    root = {"Assets": {"units": {"USD": [observation, {"val": 2}], "shares": [observation]}}}
    metrics = SecEdgarProvider().extract_metrics({"facts": {"us-gaap": root}})
    assert [(m["namespace"], m["accession"], m["unit"], m["value"]) for m in metrics] == [
        ("us-gaap", "sample", "USD", 42)
    ]


def test_indirect_requires_quoted_title_and_independent_approval(monkeypatch):
    news = {"N1": {"title": "汽车进口税率调整"}}
    issuers = {"C1": {"evidence": "出口汽车"}}
    proposal = {
        "issuer": "C1",
        "quote": "汽车进口",
        "path": "可能影响到岸价",
        "test": "核对终端价格",
    }
    for decision in (False, True):
        calls = Mock(side_effect=[{"N1": proposal}, {"N1": decision}])
        monkeypatch.setattr(review, "_call", calls)
        assert bool(indirect.assess(news, issuers)["items"]) is decision
    proposal["quote"] = "无此证据"
    monkeypatch.setattr(review, "_call", Mock(return_value={"N1": proposal}))
    assert indirect.assess(news, issuers)["state"] == "pending"


def test_translation_unrated_and_index_only(db_session, monkeypatch):
    now = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)
    for i in range(1, 4):
        db_session.add(
            bt.N(
                id=i,
                title=f"Order {i}",
                language="en",
                source=next(iter(bt.LINK_ONLY_SOURCES)) if i == 2 else "wire",
                source_id=str(i),
                url_hash=str(i),
                url="https://example.org",
                body="Sales rose",
                published_at=now,
                fetched_at=now,
            )
        )
    db_session.commit()
    state = Mock()
    state.mget.side_effect = lambda keys: [None] * len(keys)
    monkeypatch.setattr(bt, "SessionLocal", sessionmaker(bind=db_session.get_bind()))
    monkeypatch.setattr(bt, "enabled", lambda: True)
    monkeypatch.setattr(bt, "redis_lock", lambda *a, **kw: nullcontext(True))
    monkeypatch.setattr(bt, "get_redis_client", lambda: state)
    monkeypatch.setattr(bt.trial, "request_kind", lambda: "news_translate")
    monkeypatch.setattr(bt.trial, "preflight_blocked", lambda: False)
    monkeypatch.setattr(bt.trial, "record_output", Mock())

    def complete(prompt, **kw):
        assert "b2" not in json.loads(prompt)
        return json.dumps({"t1": "订单 1", "t2": "订单 2", "t3": "订单 9", "b1": "销售增长"})

    monkeypatch.setattr(
        bt, "MiniMaxProvider", Mock(return_value=Mock(is_available=True, complete=complete))
    )
    assert bt.run_batch()["written"] == 2
    db_session.expire_all()
    assert db_session.get(bt.N, 1).translated_zh == "销售增长"
    assert db_session.get(bt.N, 2).translated_zh is None
    assert db_session.get(bt.N, 3).title_zh is None
