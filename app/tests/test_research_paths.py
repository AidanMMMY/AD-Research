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
    result = bt.run_batch()
    assert result["written"] == 2
    assert result["titles"] == 2 and result["bodies"] == 1
    assert result["titles_requested"] == 3 and result["bodies_requested"] == 2
    assert result["fields_missing"] == 1 and result["fields_rejected"] == 1
    assert result["fields_unapplied"] == 0 and result["invalid_response"] == 0
    assert result["rejected_numbers"] == 1
    assert sum(v for k, v in result.items() if k.startswith("rejected_")) == 1
    db_session.expire_all()
    assert db_session.get(bt.N, 1).translated_zh == "销售增长"
    assert db_session.get(bt.N, 2).translated_zh is None
    assert db_session.get(bt.N, 3).title_zh is None

    # An unexpected model key invalidates the whole envelope, even if a
    # different key looks usable. The audit must not retain the response.
    bt.MiniMaxProvider.return_value.complete = Mock(
        return_value=json.dumps({"t3": "订单 3", "unrelated": "sensitive"})
    )
    invalid = bt.run_batch()
    assert invalid["invalid_response"] == 1 and invalid["written"] == 0
    assert invalid["fields_missing"] == 2
    assert invalid["fields_rejected"] == invalid["fields_unapplied"] == 0
    assert "sensitive" not in json.dumps(invalid)
    bt.MiniMaxProvider.return_value.complete = Mock(
        return_value='{"t3":"订单 3", "t3":"另一个意思 3"}'
    )
    ambiguous = bt.run_batch()
    assert ambiguous["invalid_response"] == 1 and ambiguous["written"] == 0
    assert ambiguous["duplicate_keys"] == 1
    db_session.expire_all()
    assert db_session.get(bt.N, 3).title_zh is None


def test_translation_preserves_numeric_meaning():
    assert bt.valid("Oil −3.5%, gold +8%", "黄金＋８％，石油-3.5%")
    assert not bt.valid("Oil -3.5%", "油价3.5%")
    assert not bt.valid("Oil 3.5%", "油价3.5")
    assert not bt.valid("Oil -3%, gold +8%", "油价+3%，黄金-8%")
    assert bt.valid("2026-12-25 sales 1,250", "2026年12月25日销售1250")
    assert bt.valid("PIB +3,5 %", "生产总值+3,5%")
    assert not bt.valid("PIB +3,5 %", "生产总值+35%")
    assert not bt.valid("GDP 3‰", "经济增长3%")
    assert not bt.valid("Cash flow -$150", "现金流150美元")
    assert bt.valid("Cash flow -$150", "现金流−150美元")


def test_translation_rotates_interior_without_increasing_candidate_budget(db_session):
    now = datetime(2026, 12, 27, 5, 2)
    old = now - timedelta(hours=23)
    middle = now - timedelta(hours=1 + (now.toordinal()*1440 + 302) % 23, minutes=15)
    for i in range(302):
        published = now if i < 200 else old
        if i == 300:
            published = middle
        if i == 301:
            published = now - timedelta(days=2)
        db_session.add(bt.N(
            id=i+1, title=f"Title {i}", language="fr", source="wire",
            source_id=str(i), url_hash=str(i), url="https://example.org",
            published_at=published, fetched_at=now,
        ))
    db_session.flush()
    results = bt.pending(db_session, now)
    assert len(results) <= 280
    assert results[0].id == 301
    assert 302 not in {r.id for r in results}


def test_coverage_counts_stale_text_and_separates_link_only(db_session):
    from scripts.audit_translation_coverage import audit

    now = datetime(2026, 12, 27, 5, 10)
    for i, (lang, hours) in enumerate([("fr", 0), ("en", 2), ("zh", 0), ("de", -1), ("fr", 26)]):
        db_session.add(bt.N(
            id=i+1, title="Hidden", language=lang, source="wire" if i else next(iter(bt.LINK_ONLY_SOURCES)),
            source_id=str(i), url_hash=str(i), url="https://example.org", title_zh="译文",
            full_content="Original", translated_zh="摘录", translation_generated_at=now-timedelta(hours=1),
            full_content_fetched_at=now, published_at=now-timedelta(hours=hours), fetched_at=now,
        ))
    db_session.flush()
    report = audit(db_session, now)
    assert report["hours"][1]["articles"] == report["hours"][1]["index_only"] == 1
    assert report["hours"][24]["articles"] == 2
    assert report["hours"][24]["text_available"] == report["hours"][24]["text_cached"] == 1
    assert report["language_24h"]["en"]["text_older_than_full"] == 1
    assert "Hidden" not in json.dumps(report)


def test_batch_and_reader_prefer_the_same_nonempty_text():
    row = bt.N(source="wire", full_content=" \n ", body="  ", summary="Short excerpt")
    assert bt.source(row) == "Short excerpt"
    row.full_content = "Unusable extraction"
    row.ai_cleanup_status = "failed"
    row.body = "Real body"
    assert bt.source(row) == "Real body"
    row.source = next(iter(bt.LINK_ONLY_SOURCES))
    assert bt.source(row) == ""


def test_batch_rejection_diagnostics_do_not_retain_payloads_or_relax_checks():
    for value, reason in (
        (None, "not_text"),
        ("untranslated", "no_chinese"),
        ("中" * 101, "length"),
        ("测试 <b>9</b>", "markup"),
        ("测试 판정선 9", "script"),
        ("测试 -9", "numbers"),
    ):
        assert bt._rejection("Test +9", value) == reason
        assert not bt.valid("Test +9", value)
    assert bt.valid("Test +9", "测试 +9")


def test_protected_translation_preserves_numbers_without_repairing_bad_output():
    source = "Oil -3.5% and gold +8%, range 2026-12-25"
    marked = bt._protect({"t1": source})["t1"]
    assert "⟦-3.5%⟧" in marked
    text = bt._unprotect(marked, "⟦2026-12-25⟧ 黄金⟦+8%⟧，油价⟦-3.5%⟧")
    assert bt.valid(source, text) and "⟦" not in text
    for bad in (marked + "⟦+8%⟧", marked.replace("+8%", "-8%"), marked + "⟧"):
        assert bt._unprotect(marked, bad) is None
    assert not bt.valid(source, bt._unprotect(marked, text + "新增10人"))
    assert bt._protect({"b2": "1" * 5800}) == {}


def test_translation_evidence_keeps_excerpts_and_unknown_times_separate(db_session):
    from scripts.audit_translation_coverage import audit

    now = datetime(2026, 12, 30, 9)
    for i, kwargs in enumerate((
        {"full_content": "full", "full_content_fetched_at": now, "translation_generated_at": now},
        {"full_content": "full"},
        {"full_content": "junk", "ai_cleanup_status": "failed", "body": "excerpt"},
        {"summary": "short"},
    )):
        db_session.add(bt.N(title="test", url="https://example.org", source="wire", language="de", source_id=str(i),
                            url_hash=str(i), translated_zh="译文", published_at=now, fetched_at=now,
                            **kwargs))
    db_session.flush()
    counts = audit(db_session, now)["language_24h"]["de"]
    assert counts["usable_full_field"] == 2
    assert counts["full_with_current_cache"] == counts["full_cache_time_unknown"] == 1
    assert counts["failed_full_field"] == counts["body_only"] == counts["summary_only"] == 1
    assert counts["text_cached"] == 4
