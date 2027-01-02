"""Exercise the real scheduler batch with SQLite, isolated Redis and a fake provider."""

import json
import re
from datetime import datetime, timedelta

import pytest

from app.services.news import batch_translation as bt
from app.services.news import translation_long as long_form
from app.services.news.acceptance import stamp
from app.tests.news.test_translation_deferral import _queue, _story

DAY = datetime(2027, 1, 2)
TIMES = [DAY + timedelta(minutes=m) for m in range(1440)]
NOW = next(t for t in TIMES if long_form.slot(t) and t.minute % 4 != 1)
SRC = "Copper demand remained stable. " * 27
ZH = "铜需求保持稳定。" * 27
BODY = "\n\n".join(SRC + f"Output rose +{i}%." for i in range(1, 5))


def article(i=1, **kw):
    row = _story(
        i,
        NOW,
        title_zh="铜需求",
        full_content=BODY,
        full_content_fetched_at=NOW,
        ai_cleanup_status="cleaned",
        **kw,
    )
    stamp(row, "fetch")
    return row


def reply(prompt, **kwargs):
    wire = json.loads(prompt)
    assert len(wire) <= 24 and sum(map(len, wire.values())) <= 5800
    assert kwargs["max_tokens"] <= 4096
    return json.dumps(
        {
            k: "新闻" if k.startswith("t") else ZH + "产出增加" + re.findall("⟦.*?⟧", v)[-1] + "。"
            for k, v in wire.items()
        }
    )


@pytest.fixture
def queue(db_session, monkeypatch, _isolated_test_redis):
    if _isolated_test_redis is None:
        pytest.skip("needs isolated Redis")
    provider = _queue(db_session, monkeypatch, _isolated_test_redis, NOW)
    provider.complete.side_effect = reply
    monkeypatch.setenv("NEWS_TRANSLATION_LONG", "1")
    monkeypatch.setattr(bt.recovery, "active", lambda: True)
    monkeypatch.setattr(bt.recovery, "recover", lambda *a, **kw: pytest.fail("extra call"))
    return provider, _isolated_test_redis


def test_title_first_continues_after_checkpoint_without_partial_writes(
    db_session, queue, monkeypatch
):
    provider, cache = queue
    db_session.add_all([article(), *(_story(i, NOW) for i in range(2, 42))])
    db_session.commit()
    first = bt.run_batch()
    assert first["titles"] == first["written"] == 16
    assert first["long_checkpoint"] == 1 and first["long_saved"] == first["fields_missing"] == 0
    assert first["long_parts_requested"] == first["long_parts_passed"] == 3
    assert db_session.get(bt.N, 1).translated_zh is None
    assert long_form.active(cache, NOW) == [1]
    assert 28790 < cache.ttl(long_form._PREFIX + "1") <= 28800
    assert "Copper" not in cache.get(long_form._PREFIX + "1")
    # Ordinary minutes must not try again from scratch.
    with monkeypatch.context() as scoped:
        scoped.setattr(long_form, "slot", lambda _: False)
        assert bt.run_batch()["titles"] == 16
        assert not any(k.startswith("b1") for k in json.loads(provider.complete.call_args.args[0]))
    done = bt.run_batch()
    assert done["long_resumed"] == done["bodies"] == done["long_saved"] == 1
    assert done["long_parts_requested"] == 1
    assert provider.complete.call_count == 3
    assert long_form.active(cache, NOW) == []
    db_session.expire_all()
    row = db_session.get(bt.N, 1)
    assert row.full_content == BODY
    assert row.translated_zh == "\n\n".join(ZH + f"产出增加+{i}%。" for i in range(1, 5))
    assert "Copper" not in str(done) and ZH not in str(done)


@pytest.mark.parametrize("failure", ["swapped", "missing", "tiny", "markup", "bad_type"])
def test_bad_part_fails_closed_and_only_passed_pieces_resume(db_session, queue, failure):
    provider, cache = queue
    db_session.add(article())
    db_session.commit()

    def corrupt(prompt, **kw):
        output = json.loads(reply(prompt, **kw))
        if failure == "swapped":
            output["b1p0"], output["b1p2"] = output["b1p2"], output["b1p0"]
        if failure == "missing":
            del output["b1p0"]
        if failure == "tiny":
            output["b1p0"] = "省略+1%"
        if failure == "markup":
            output["b1p0"] += "<img>"
        if failure == "bad_type":
            output["b1p0"] = 12
        return json.dumps(output)

    provider.complete.side_effect = corrupt
    res = bt.run_batch()
    assert res["written"] == 0 and res["long_checkpoint"] == 1
    if failure == "missing":
        assert res["fields_missing"] == res["long_parts_missing"] == 1
    elif failure == "swapped":
        assert res["body_number_errors"] == 1 and res["long_parts_rejected"] == 2
    else:
        assert res["fields_rejected"] == res["long_parts_rejected"] == 1
    assert 21590 < cache.ttl(bt.PREFIX + "1") <= 21600
    assert "b1p0" not in cache.get(long_form._PREFIX + "1")
    assert db_session.get(bt.N, 1).translated_zh is None
    assert not bt.run_batch()["written"]
    assert provider.complete.call_count == 1
    cache.delete(bt.PREFIX + "1")  # Simulated expiry in the isolated test cache.
    provider.complete.side_effect = reply
    assert bt.run_batch()["long_saved"] == 1
    assert "b1p4" not in json.loads(provider.complete.call_args.args[0])


def test_corrected_article_binds_new_version_and_preserves_stale_translation(db_session, queue):
    provider, _ = queue
    db_session.add(
        article(translated_zh="此前译文", translation_generated_at=NOW - timedelta(hours=1))
    )
    db_session.commit()
    assert bt.run_batch()["long_checkpoint"] == 1
    row = db_session.get(bt.N, 1)
    assert row.translated_zh == "此前译文"
    row.full_content = BODY.replace("+1%", "+9%")
    stamp(row, "fetch")
    db_session.commit()
    fresh = bt.run_batch()
    assert fresh["long_resumed"] == fresh["long_saved"] == 0
    assert "+9%" in provider.complete.call_args.args[0]
    assert bt.run_batch()["stale_refreshed"] == 1
    db_session.expire_all()
    assert "+9%" in db_session.get(bt.N, 1).translated_zh


def test_concurrent_change_during_call_discards_old_translation(db_session, queue):
    provider, cache = queue
    db_session.add(article())
    db_session.commit()
    assert bt.run_batch()["long_checkpoint"] == 1

    def concurrent(prompt, **kw):
        row = db_session.get(bt.N, 1)
        row.translated_zh = "刚刚手动翻译"
        row.translation_generated_at = NOW
        db_session.commit()
        return reply(prompt, **kw)

    provider.complete.side_effect = concurrent
    res = bt.run_batch()
    assert res["long_changed"] == 1 and res["long_saved"] == 0
    assert long_form.active(cache, NOW) == []
    db_session.expire_all()
    assert db_session.get(bt.N, 1).translated_zh == "刚刚手动翻译"


def test_stale_receipt_restricted_or_duplicate_never_gets_reserved_slot(
    db_session, queue, monkeypatch
):
    provider, _ = queue
    old = article(1)
    old.full_content += " Changed."
    restricted = article(
        2, body_html="<저작권자(c) 연합뉴스, 무단 전재-재배포, AI 학습 및 활용 금지>"
    )
    db_session.add_all([old, restricted, article(3, duplicate_of=1), article(4)])
    db_session.commit()
    monkeypatch.setattr(bt, "pending", lambda *_: [])
    assert bt.run_batch()["long_checkpoint"] == 1
    assert all(k.startswith("b4p") for k in json.loads(provider.complete.call_args.args[0]))


def test_does_not_cut_a_number_or_fix_missing_paragraphs():
    raw = ("Copper rose +1.375%. " * 220).strip()
    parts = long_form.split(raw)
    assert len(parts) >= 2
    assert "".join(sep + s for sep, s in parts) == raw
    assert all(s.endswith("%.") for _, s in parts)
    assert not long_form.split("a" * 3001)
    assert not long_form.split("Copper\n1.35\nGold")
    assert not long_form.split("Line.\n" * 65)


def test_reserved_slots_rotate_without_consuming_priority():
    slots = [t for t in TIMES if long_form.slot(t)]
    assert 130 <= len(slots) <= 145
    assert all(t.minute % 3 != 0 for t in slots)
    assert {t.minute % 4 for t in slots} == {0, 1, 2, 3}


@pytest.mark.parametrize(
    ("rank", "day", "allowed"), [(3, 15, True), (4, 15, False), (3, 14, False)]
)
def test_named_date_must_pass_local_and_full_proof(
    db_session, queue, monkeypatch, rank, day, allowed
):
    provider, _ = queue
    monkeypatch.setenv("NEWS_TRANSLATION_CALENDAR", "1")
    row = article(importance=rank)
    row.full_content = "On Jan 15, " + BODY
    stamp(row, "fetch")
    db_session.add(row)
    db_session.commit()

    def dated(prompt, **kw):
        output = json.loads(reply(prompt, **kw))
        if "b1p0" in output:
            output["b1p0"] = f"1月{day}日，" + output["b1p0"].replace("⟦", "").replace("⟧", "")
        return json.dumps(output)

    provider.complete.side_effect = dated
    first = bt.run_batch()
    assert first["long_checkpoint"] == 1
    if allowed:
        done = bt.run_batch()
        assert done["calendar_saved"] == done["long_assembled"] == done["long_saved"] == 1
        assert db_session.get(bt.N, 1).translated_zh.startswith("1月15日")
    else:
        assert first["long_parts_rejected"] == first["body_number_errors"] == 1
        assert not bt.run_batch()["written"]
        assert db_session.get(bt.N, 1).translated_zh is None


def test_reject_whole_body_even_if_parts_pass(db_session, queue, monkeypatch):
    _, cache = queue
    db_session.add(article())
    db_session.commit()
    assert bt.run_batch()["long_checkpoint"] == 1
    normal = bt._rejection
    monkeypatch.setattr(
        bt, "_rejection", lambda src, text: "markup" if src == BODY else normal(src, text)
    )
    done = bt.run_batch()
    assert done["long_assembled"] == done["rejected_markup"] == 1
    assert done["long_saved"] == done["written"] == 0
    assert cache.get(bt.PREFIX + "1") == "recheck"
    assert db_session.get(bt.N, 1).translated_zh is None


def test_resume_outside_primary_window_before_new_work(db_session, queue, monkeypatch):
    provider, _ = queue
    db_session.add(article())
    db_session.commit()
    assert bt.run_batch()["long_checkpoint"] == 1
    second = article(2)
    db_session.add(second)
    db_session.commit()
    monkeypatch.setattr(bt, "pending", lambda *_: [second])
    assert bt.run_batch()["long_saved"] == 1
    assert set(json.loads(provider.complete.call_args.args[0])) == {"b1p6"}


def test_invalid_batch_or_422_has_no_checkpoint(db_session, queue):
    provider, cache = queue
    db_session.add(article())
    db_session.commit()
    provider.complete.side_effect = bt.trial.BatchRejected("422")
    with pytest.raises(bt.trial.BatchRejected):
        bt.run_batch()
    assert cache.get(bt.PREFIX + "1") == "batch_422"
    assert not long_form.active(cache, NOW)
    cache.delete(bt.PREFIX + "1")
    assert bt.run_batch()["skip_reason"] == "repeated_batch_422"
    assert provider.complete.call_count == 1


def test_checkpoint_respects_cooldown_and_new_work_gets_next_slot(db_session, queue):
    provider, cache = queue
    db_session.add(article())
    db_session.commit()
    assert bt.run_batch()["long_checkpoint"] == 1
    cache.set(bt.PREFIX + "1", "recheck", ex=21600)
    db_session.add(article(2))
    db_session.commit()
    assert bt.run_batch()["long_checkpoint"] == 1
    assert all(k.startswith("b2p") for k in json.loads(provider.complete.call_args.args[0]))
    assert provider.complete.call_count == 2


def test_very_long_resume_reaches_etl_without_draft_or_extra_calls(db_session, queue, monkeypatch):
    from app.core import database
    from app.models.etl import ETLLog
    from app.services.news import scheduler_jobs

    provider, _ = queue
    row = article()
    row.full_content = "\n".join(SRC + f"Output rose +{n}%." for n in range(1, 11))
    assert 8000 < len(row.full_content) < 9999
    stamp(row, "fetch")
    db_session.add(row)
    db_session.commit()
    monkeypatch.setattr(database, "SessionLocal", bt.SessionLocal)
    run = scheduler_jobs._record_etl("news_translate_multilingual_1m")(bt.run_batch)
    for _ in range(3):
        run()
        db_session.expire_all()
        assert db_session.get(bt.N, 1).translated_zh is None
    run()
    db_session.expire_all()
    assert db_session.get(bt.N, 1).translated_zh.endswith("+10%。")
    assert provider.complete.call_count == 4
    logs = db_session.query(ETLLog).order_by(ETLLog.id).all()
    assert [r.records_count for r in logs] == [0, 0, 0, 1]
    assert [r.extra_data["long_checkpoint"] for r in logs] == [1, 1, 1, 0]
    assert [r.extra_data["long_saved"] for r in logs] == [0, 0, 0, 1]
    assert all("Copper" not in str(r.extra_data) and ZH not in str(r.extra_data) for r in logs)


def test_corrupt_cached_segment_never_becomes_translation(db_session, queue):
    provider, cache = queue
    db_session.add(article())
    db_session.commit()
    assert bt.run_batch()["long_checkpoint"] == 1
    key = long_form._PREFIX + "1"
    stored = json.loads(cache.get(key))
    stored["good"]["b1p2"] = ZH + "产出增加+8%。"
    cache.set(key, json.dumps(stored), ex=300)
    assert bt.run_batch()["long_saved"] == 1
    assert set(json.loads(provider.complete.call_args.args[0])) == {"b1p2", "b1p6"}
    db_session.expire_all()
    assert "+8%" not in db_session.get(bt.N, 1).translated_zh
