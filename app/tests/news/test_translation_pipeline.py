"""Run translation admission, recovery and retry with a local database and fake providers."""

import json
from collections import Counter
from datetime import datetime
from unittest.mock import Mock

import pytest

from app.services.news import batch_translation as bt
from app.services.news import translation_recovery as rec
from app.services.news import translation_retry as retry
from app.services.news.crawler.types import RawArticle
from app.services.news.normalizer import NewsNormalizer
from app.services.news.translation_input import translation_restriction
from app.services.news.translation_service import NewsTranslationService
from app.tests.news.test_translation_deferral import _queue, _story

NOW = datetime(2027, 1, 1, 1, 5)
NOTICE = "<저작권자(c) 연합뉴스, 무단 전재-재배포, AI 학습 및 활용 금지>"
BODY = "Oil +3%\n\nCopper -2%"


@pytest.fixture
def queue(db_session, monkeypatch, _isolated_test_redis):
    if _isolated_test_redis is None:
        pytest.skip("test-only Redis")
    provider = _queue(db_session, monkeypatch, _isolated_test_redis, NOW)
    provider.model = "primary"
    monkeypatch.setattr(rec, "active", lambda: False)
    return provider, _isolated_test_redis


def test_source_and_mixed_lane(db_session, queue):
    provider, cache = queue
    ko = _story(1, NOW, body="한국어 기사", body_html=NOTICE)
    ko.language = "ko"
    db_session.add_all([ko, _story(2, NOW, title_zh="新闻", body="<p>Oil +5%</p><p>Gas</p>")])
    db_session.commit()
    provider.complete.return_value = '{"b2":"油价+5%\\n天然气"}'
    r = bt.run_batch()
    assert r["restricted_rows"] == r["restricted_bodies"] == r["format_input"] == 1
    assert r["source_body_requested"] == r["source_body_written"] == 1
    assert r["titles_requested"] == 0
    assert json.loads(provider.complete.call_args.args[0]) == {"b2": "Oil ⟦+5%⟧\n\nGas"}
    assert cache.get(bt.PREFIX + "1") == "source_restricted"
    assert db_session.get(bt.N, 2).body.startswith("<p>")
    assert db_session.get(bt.N, 1).translated_zh is None


def test_ingest_preserves_hidden_notice(db_session, queue):
    provider, _ = queue
    raw = RawArticle(
        source="zhm_yna",
        language="ko",
        url="https://example.org/test",
        title="한국어 뉴스",
        body="한국어 기사",
        body_html=NOTICE,
        published_at=NOW,
    )
    row = NewsNormalizer(db_session)._normalize(raw)
    db_session.commit()
    assert row.body_html == NOTICE and translation_restriction(row)
    res = bt.run_batch()
    assert res["restricted_rows"] == 1 and res["skip_reason"] == "no_eligible_input"
    provider.complete.assert_not_called()
    service = NewsTranslationService(db_session)
    assert service.auto_translate(row.id)["reason"] == "source_restricted"
    assert service.translate_title_if_needed(row) is None
    with pytest.raises(ValueError, match="来源声明"):
        service.translate(row.id, force=True)


@pytest.mark.parametrize(
    "reply",
    [
        {"b1p0": "油价+3%", "b1p1": "铜价-2%"},
        {"b1p0": "油价+3%"},
        {"b1p0": "油价-2%", "b1p1": "铜价+3%"},
        {"b1p0": "油价+3%", "b1p1": "铜价-2%\n新段落"},
    ],
)
def test_split_retry_is_atomic(db_session, queue, reply):
    provider, cache = queue
    db_session.add(_story(1, NOW, title_zh="新闻", full_content=BODY))
    db_session.commit()
    provider.complete.return_value = '{"b1":"油价30%\\n铜价-2%"}'
    result = bt.run_batch()
    assert result["full_field_requested"] == result["full_field_number_errors"] == 1
    assert not result["bodies"]
    assert not bt.run_batch()["written"]
    provider.complete.assert_called_once()
    assert 21590 < cache.ttl(bt.PREFIX + "1") <= 21600
    cache.delete(bt.PREFIX + "1")  # Simulate expiry on an isolated Redis only.
    provider.complete.return_value = json.dumps(reply)
    result = bt.run_batch()
    assert set(json.loads(provider.complete.call_args.args[0])) == {"b1p0", "b1p1"}
    assert result["split_requested"] == result["bodies_requested"] == 1
    assert result["split_saved"] == result["bodies"] == int(reply.get("b1p1") == "铜价-2%")
    assert db_session.get(bt.N, 1).translated_zh == (
        "油价+3%\n\n铜价-2%" if result["bodies"] else None
    )


def test_split_respects_changed_version_and_budget(queue):
    _, cache = queue
    cache.set(retry.fingerprint("b1", BODY), "retry")
    for material in (
        {"b1": BODY + " updated"},
        {"b1": BODY, **{f"t{i}": "hello" for i in range(23)}},
        {"b1": BODY, "b2": "A" * (5800 - len(BODY))},
    ):
        wire, plans = retry.prepare(material, {}, cache, Counter())
        assert wire == material and not plans


@pytest.mark.parametrize("ok", [True, False])
def test_layout_needs_review_and_successful_write(db_session, queue, monkeypatch, ok):
    provider, cache = queue
    monkeypatch.setattr(rec, "active", lambda: True)
    mock = Mock(side_effect=[{}, {"b1": ok}])
    monkeypatch.setattr(rec, "_call", mock)
    db_session.add(_story(1, NOW, title_zh="标题", body="Time 09:30", importance=4))
    db_session.commit()
    provider.complete.return_value = '{"b1":"时间⟦09⟧：⟦30⟧"}'
    result = bt.run_batch()
    assert mock.call_args.args[1]["b1"]["translation"] == "时间09：30"
    assert result["bodies"] == result["format_saved"] == result["layout_saved"] == int(ok)
    assert result["verify_saved"] == int(ok)
    assert result.get("rejected_numbers", 0) == int(not ok)


def test_bad_entity_cannot_block_valid_sibling(db_session, queue):
    provider, _ = queue
    db_session.add_all(
        [
            _story(1, NOW, title_zh="新闻", body="&#" + "9" * 6000 + ";"),
            _story(2, NOW, title_zh="标题", body="Oil price +3%"),
        ]
    )
    db_session.commit()
    provider.complete.return_value = '{"b2":"油价+3%"}'
    result = bt.run_batch()
    assert result["source_body_requested"] == result["bodies"] == 1
    assert set(json.loads(provider.complete.call_args.args[0])) == {"b2"}
