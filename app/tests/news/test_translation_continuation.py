"""Bounded re-entry for checked fragments. No external requests or source bodies."""

import json
from datetime import timedelta

import pytest

from app.services.news import batch_translation as bt
from app.services.news import translation_long as lf
from app.services.news.acceptance import stamp
from app.services.news.translation_calendar import calendar_conflict, calendar_proof
from app.tests.news.test_translation_deferral import _queue
from app.tests.news.test_translation_long import NOW, TIMES, article, reply

OFFSET = next(t for t in TIMES if t > NOW and lf.continuation(t))
NEW = next(t for t in TIMES if t > NOW and lf.slot(t) and (lf._tick(t) // 7) % 3 == 2)


@pytest.fixture
def env(db_session, monkeypatch, _isolated_test_redis):
    if _isolated_test_redis is None:
        pytest.skip("requires isolated test redis")
    cache = _isolated_test_redis
    monkeypatch.setenv("NEWS_TRANSLATION_LONG", "1")
    monkeypatch.setenv("NEWS_TRANSLATION_CALENDAR", "1")
    monkeypatch.setattr(bt.recovery, "active", lambda: True)
    monkeypatch.setattr(bt.recovery, "recover", lambda *a, **kw: pytest.fail("extra call"))

    def dispatch(now, response):
        provider = _queue(db_session, monkeypatch, cache, now)
        provider.complete.side_effect = response
        result = bt.run_batch()
        assert provider.complete.call_count <= 1
        return result

    return cache, dispatch


def long_story(i):
    row = article(i)
    row.full_content = "\n".join(
        "Copper demand remained stable. " * 7 + f"Output rose +{n}%." for n in range(1, 16)
    )
    stamp(row, "fetch")
    return row


def reject_one(prompt, **kw):
    results = json.loads(reply(prompt, **kw))
    assert "b1p2" in results
    results["b1p2"] = results["b1p2"].replace("+3%", "+33%")
    return json.dumps(results)


def test_only_one_short_hold_for_same_version(db_session, env):
    cache, dispatch = env
    db_session.add(long_story(1))
    db_session.commit()
    result = dispatch(NOW, reject_one)
    assert result["long_quick_hold"] == result["body_number_errors"] == 1
    assert result["long_parts_passed"] >= 9
    assert 170 < cache.ttl(bt.PREFIX + "1") <= 180
    assert "33%" not in cache.get(lf._PREFIX + "1")
    assert not dispatch(OFFSET, lambda *_: pytest.fail("skipped cooldown"))["written"]
    cache.delete(bt.PREFIX + "1")  # Expire only this isolated row hold.
    result = dispatch(OFFSET, reject_one)
    assert result["long_resumed"] == result["long_resume_only"] == 1
    assert result["long_quick_hold"] == 0
    assert cache.ttl(bt.PREFIX + "1") > 21590
    assert db_session.get(bt.N, 1).translated_zh is None


def test_continuation_finishes_without_displacing_new_admissions(db_session, env):
    cache, dispatch = env
    db_session.add(long_story(1))
    db_session.commit()
    assert dispatch(NOW, reject_one)["long_quick_hold"]
    db_session.add(long_story(2))
    db_session.commit()
    cache.delete(bt.PREFIX + "1")
    assert list(lf.candidates(db_session, NEW, [1]))[:2] == [2, 1]
    assert list(lf.candidates(db_session, OFFSET, [1])) == [1]

    def finish(prompt, **kw):
        fields = json.loads(prompt)
        assert "b1p2" in fields and "b1p1" not in fields
        assert not any(k.startswith("b2") for k in fields)
        return reply(prompt, **kw)

    result = dispatch(OFFSET, finish)
    assert result["long_assembled"] == result["long_saved"] == 1
    assert db_session.get(bt.N, 1).translated_zh.count("产出") == 15


def test_original_cooldown_and_hard_24h_boundary(db_session, env):
    cache, dispatch = env
    db_session.add(long_story(1))
    db_session.commit()
    cache.set(bt.PREFIX + "1", "recheck", ex=21600)
    assert not dispatch(NOW, lambda *_: pytest.fail("must not call"))["written"]
    assert cache.ttl(bt.PREFIX + "1") > 21590
    assert lf.candidates(db_session, NOW + timedelta(hours=24, minutes=1), [1]) == {}


def test_offset_never_takes_body_first_or_starts_new_work():
    slots = [t for t in TIMES if lf.continuation(t)]
    assert 130 <= len(slots) <= 145
    assert all(t.minute % 3 and not lf.slot(t) for t in slots)
    assert {t.minute % 4 for t in slots} == {0, 1, 2, 3}


def test_continuation_follows_completed_hold_even_across_midnight():
    week = [t + timedelta(days=d) for d in range(7) for t in TIMES]
    base = [t for t in week if lf.slot(t)]
    after = [t + timedelta(minutes=6) for t in base]
    assert all(lf.continuation(t) for t in after)
    assert all(not lf.continuation(t + timedelta(minutes=3)) for t in base)
    assert any(a.date() < b.date() for a, b in zip(base, after, strict=True))
    for minute, elapsed in [(31, 8), (38, 5)]:
        start = NOW.replace(hour=11, minute=minute)
        assert lf.slot(start)
        due = next(t for t in TIMES if t > start and lf.continuation(t))
        assert due > start + timedelta(seconds=elapsed + 180)


# De-identified numeric shapes from three January 2 source paragraphs.
# Candidate translations below are simulated. Failed model output was not retained.
@pytest.mark.parametrize(
    ("src", "answer", "previous"),
    [
        (
            "The third quarter of 2027. Event 2026 on 19 November.",
            "2027年第三季度。活动2026于11月19日。",
            True,
        ),
        ("Phase 3, 22. Decision of June 28, 2027.", "阶段3，22。决定日期为2027年6月28日。", True),
        (
            "In 2026, $30 to $255, more than 765% in one period.",
            "在2026年，$30到$255，在一个周期内超过765%。",
            False,
        ),
        (
            "$1 million, $128,000, about 7% since May 2023, about 10.5%.",
            "$1 million，$128,000，约7%，自2023年5月以来，约10.5%。",
            False,
        ),
    ],
)
def test_redacted_numeric_shapes(src, answer, previous):
    old = calendar_proof(src, answer, "en", bt._rejection)
    assert bool(old) == previous
    new = calendar_proof(src, answer, "en", bt._rejection, periods=True)
    assert new or bt.valid(src, answer)
    assert not calendar_conflict(src, answer, "en", periods=True)


@pytest.mark.parametrize(
    ("src", "answer"),
    [
        ("Since May 2023", "自2023年6月起"),
        ("Since May 2023", "自2024年5月起"),
        ("Since May 2023", "自2023年5月1日起"),
        ("Since May 2023", "自2023年5月1号起"),
        ("Since May 2023", "自2023年5月另有3人"),
        ("Since May 2023", "自2023年5月起，截至2023年5月"),
        ("Since May 2023, +7%", "自2023年5月以来，-7%"),
        ("Since May 2023, +7%", "+7%，自2023年5月起"),
        ("May 2023", "2023年5月"),
        ("August", "8月"),
        ("Since may 2023", "自2023年5月起"),
        ("In May 2023-2024", "2023年5月到2024年"),
        ("From May 2023 million", "2023年5月"),
        ("5 orders since May 2023", "自2023年5月以来有订单"),
        ("Since May 2023, $30", "自2023年5月以来€30"),
    ],
)
def test_reject_unproven_month_year(src, answer):
    assert not calendar_proof(src, answer, "en", bt._rejection, periods=True)
    if bt.valid(src, answer):
        assert calendar_conflict(src, answer, "en", periods=True)


def test_changed_version_cannot_restart_on_continuation_slot(db_session, env):
    cache, dispatch = env
    db_session.add(long_story(1))
    db_session.commit()
    assert dispatch(NOW, reply)["long_checkpoint"]
    row = db_session.get(bt.N, 1)
    row.full_content = row.full_content.replace("+1%", "+17%")
    stamp(row, "fetch")
    db_session.commit()
    assert not dispatch(OFFSET, lambda *_: pytest.fail("must wait for a base slot"))["written"]
    assert lf.active(cache, OFFSET) == [1]


@pytest.mark.parametrize("rank", [2, 4])
def test_month_year_complete_submission_respects_importance(db_session, env, rank):
    _, dispatch = env
    row = long_story(1)
    row.importance = rank
    row.full_content = "Since May 2023, " + row.full_content
    stamp(row, "fetch")
    db_session.add(row)
    db_session.commit()

    def with_period(prompt, **kw):
        results = json.loads(reply(prompt, **kw))
        # The date and the gain each retain their original digits.
        results["b1p0"] = "自⟦2023⟧年5月起，" + results["b1p0"]
        return json.dumps(results)

    initial = dispatch(NOW, with_period)
    assert initial["long_parts_rejected"] == int(rank == 4)
    if rank == 4:
        assert db_session.get(bt.N, 1).translated_zh is None
    else:
        done = dispatch(OFFSET, reply)
        assert done["long_saved"] == done["calendar_saved"] == 1
        assert db_session.get(bt.N, 1).translated_zh.startswith("自2023年5月起")


def test_unusable_envelope_or_many_rejections_do_not_shorten_hold(db_session, env):
    cache, dispatch = env
    db_session.add(long_story(1))
    db_session.commit()

    def bad(prompt, **kw):
        results = json.loads(reply(prompt, **kw))
        for k in list(results)[:3]:
            results[k] = "错误99%"
        return json.dumps(results)

    result = dispatch(NOW, bad)
    assert result["long_parts_rejected"] == result["long_veto_changed"] == 3
    assert sum(v for k, v in result.items() if k.startswith("long_veto_")) == 3
    assert not result["long_quick_hold"]
    assert cache.ttl(bt.PREFIX + "1") > 21590


def test_blank_lines_are_layout_not_translation_keys(db_session, env):
    _, dispatch = env
    row = long_story(1)
    row.full_content = row.full_content.replace("\n", "\n" * 5)
    stamp(row, "fetch")
    db_session.add(row)
    db_session.commit()
    seen = []

    def translate(prompt, **kw):
        seen.extend(json.loads(prompt))
        return reply(prompt, **kw)

    first = dispatch(NOW, translate)
    assert first["long_checkpoint"] == 1
    assert db_session.get(bt.N, 1).translated_zh is None
    final = dispatch(OFFSET, translate)
    assert final["long_resumed"] == final["long_saved"] == 1
    db_session.expire_all()
    result = db_session.get(bt.N, 1).translated_zh
    assert len(result.split("\n" * 5)) == result.count("产出") == 15
    assert result.count("\n") == 70
    assert seen == [f"b1p{i * 5}" for i in range(15)]


def test_split_limits_still_apply_to_real_content():
    raw = "\n\n".join(["Copper rose +3%."] * 64)
    parts = lf.split(raw)
    assert "".join(sep + value for sep, value in parts) == raw
    assert not lf.split(raw + "\n\nGold fell.")
    assert not lf.split(raw.replace("Copper rose +3%.", "3.2", 1))
    assert not lf.split("\n" * 70)
