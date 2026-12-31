"""A rejected batch must not immediately monopolize the next translation slot."""

import json
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from sqlalchemy.orm import sessionmaker

from app.services.news import batch_translation as bt


@pytest.mark.parametrize(
    ("validation_error", "store_down"), [(True, False), (False, False), (True, True)]
)
def test_defers_only_submitted_rows_after_upstream_422(
    db_session, monkeypatch, _isolated_test_redis, validation_error, store_down
):
    cache = _isolated_test_redis
    if cache is None:
        pytest.skip("needs isolated Redis")
    now = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)
    for i in range(1, 21):
        db_session.add(
            bt.N(
                id=i,
                title="Order",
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
    monkeypatch.setattr(bt, "get_redis_client", lambda: cache)
    monkeypatch.setattr(bt.trial, "request_kind", lambda: "news_translate")
    monkeypatch.setattr(bt.trial, "preflight_blocked", lambda: False)
    monkeypatch.setattr(bt.trial, "record_output", Mock())
    cls = bt.trial.BatchRejected if validation_error else bt.trial.TrialPaused
    provider = Mock()
    provider.complete.side_effect = cls("unavailable")
    monkeypatch.setattr(bt, "MiniMaxProvider", lambda **kw: provider)
    if store_down:
        monkeypatch.setattr(cache, "pipeline", Mock(side_effect=bt.RedisError()))
    with pytest.raises(cls):
        bt.run_batch()
    assert provider.complete.call_count == 1
    bt.trial.record_output.assert_not_called()
    # The scheduler rotates oldest/newest priority with the clock.
    submitted = set(json.loads(provider.complete.call_args.args[0]))
    remaining = {f"t{i}" for i in range(1, 21)} - submitted
    assert len(submitted) == 16 and len(remaining) == 4
    for i in range(1, 21):
        ttl = cache.ttl(bt.PREFIX + str(i))
        if validation_error and not store_down and f"t{i}" in submitted:
            assert 898 <= ttl <= 900
        else:
            assert ttl == -2
        assert db_session.get(bt.N, i).title_zh is None
    if validation_error and not store_down:
        provider.complete.side_effect = None
        provider.complete.return_value = json.dumps({min(remaining): "订单"})
        result = bt.run_batch()
        assert set(json.loads(provider.complete.call_args.args[0])) == remaining
        assert result["written"] == 1 and result["fetched"] == 4


@pytest.mark.parametrize(
    ("lengths", "used", "expected"),
    [
        ([3200, 2500, 400, 300], 0, [1, 4, 3, 2]),
        ([6100, 2500, 400, 300], 100, [2, 4, 3]),
        ([6100, 2500, 400, 300], 0, [1, 4, 3, 2]),
        ([16001, 0, 5100, 5100], 700, [3, 4]),
        ([300, 6000], 5700, []),
    ],
)
def test_translation_fill_preserves_first_eligible_story(lengths, used, expected):
    rows = {
        i: bt.N(id=i, source="wire", body="a" * length) for i, length in enumerate(lengths, start=1)
    }
    assert bt._body_order([99, *rows], rows, used) == expected


def test_batch_fills_around_priority_without_extra_calls(
    db_session, monkeypatch, _isolated_test_redis
):
    now = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)
    rows = [
        bt.N(
            id=i,
            source="wire",
            source_id=str(i),
            language="en",
            url_hash=str(i),
            title="News",
            title_zh="新闻",
            url="https://example.org",
            body="a" * size,
            published_at=now,
            fetched_at=now,
        )
        for i, size in enumerate([3200, 2500, 400, 300], start=1)
    ]
    db_session.add_all(rows)
    db_session.commit()
    monkeypatch.setattr(bt, "SessionLocal", sessionmaker(bind=db_session.get_bind()))
    monkeypatch.setattr(bt, "pending", lambda *_: rows)
    monkeypatch.setattr(bt, "enabled", lambda: True)
    monkeypatch.setattr(bt, "redis_lock", lambda *a, **kw: nullcontext(True))
    monkeypatch.setattr(bt, "get_redis_client", lambda: _isolated_test_redis)
    monkeypatch.setattr(bt.trial, "request_kind", lambda: "news_translate")
    monkeypatch.setattr(bt.trial, "preflight_blocked", lambda: False)
    monkeypatch.setattr(bt.trial, "record_output", Mock())
    provider = Mock()
    provider.complete.return_value = json.dumps({"b1": "示例", "b4": "示例", "b3": "示例"})
    monkeypatch.setattr(bt, "MiniMaxProvider", lambda **kw: provider)
    result = bt.run_batch()
    assert provider.complete.call_count == 1
    assert list(json.loads(provider.complete.call_args.args[0])) == ["b1", "b4", "b3"]
    assert result["written"] == result["bodies"] == 3
    assert not rows[1].translated_zh


def _queue(db, monkeypatch, redis, now):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.replace(tzinfo=tz)

    monkeypatch.setattr(bt, "datetime", Clock)
    monkeypatch.setattr(bt, "SessionLocal", sessionmaker(bind=db.get_bind()))
    monkeypatch.setattr(bt, "enabled", lambda: True)
    monkeypatch.setattr(bt, "redis_lock", lambda *a, **kw: nullcontext(True))
    monkeypatch.setattr(bt, "get_redis_client", lambda: redis)
    monkeypatch.setattr(bt.trial, "request_kind", lambda: "news_translate")
    monkeypatch.setattr(bt.trial, "preflight_blocked", lambda: False)
    monkeypatch.setattr(bt.trial, "record_output", Mock())
    provider = Mock()
    monkeypatch.setattr(bt, "MiniMaxProvider", lambda **kw: provider)
    return provider


def _story(i, when, **kw):
    return bt.N(
        id=i,
        title="News",
        language="en",
        source="wire",
        source_id=str(i),
        url_hash=str(i),
        url="https://example.org",
        published_at=when,
        fetched_at=when,
        **kw,
    )


def test_older_body_survives_saturated_title_windows(db_session, monkeypatch, _isolated_test_redis):
    now = datetime(2026, 12, 29, 1, 3)
    provider = _queue(db_session, monkeypatch, _isolated_test_redis, now)
    db_session.add_all(_story(i, now) for i in range(1, 201))
    db_session.add_all(_story(i, now - timedelta(hours=23)) for i in range(201, 301))
    db_session.add(_story(301, now - timedelta(hours=9), title_zh="新闻", body="a" * 5790))
    db_session.commit()
    provider.complete.return_value = '{"b301":"译文"}'
    result = bt.run_batch()
    assert result["bodies"] == result["body_first"] == 1
    assert len(bt.pending(db_session, now)) <= 280
    assert provider.complete.call_count == 1
    submitted = json.loads(provider.complete.call_args.args[0])
    assert list(submitted)[0] == "b301" and sum(map(len, submitted.values())) <= 5800
    assert result["titles_requested"] == 2


def test_no_unchanged_422_replay_after_row_pause(db_session, monkeypatch, _isolated_test_redis):
    now = datetime(2026, 12, 29, 1, 4)
    cache = _isolated_test_redis
    provider = _queue(db_session, monkeypatch, cache, now)
    db_session.add(_story(1, now))
    db_session.commit()
    provider.complete.side_effect = bt.trial.BatchRejected("422")
    with pytest.raises(bt.trial.BatchRejected):
        bt.run_batch()
    cache.delete(bt.PREFIX + "1")
    assert bt.run_batch()["skip_reason"] == "repeated_batch_422"
    assert provider.complete.call_count == 1
    cache.delete(bt.PREFIX + "1")
    db_session.get(bt.N, 1).title = "Correction"
    db_session.commit()
    provider.complete.side_effect = None
    provider.complete.return_value = '{"t1":"更正"}'
    assert bt.run_batch()["titles"] == 1
    assert provider.complete.call_count == 2


def test_failed_numbers_are_deferred_even_when_title_succeeds(
    db_session, monkeypatch, _isolated_test_redis
):
    now = datetime(2026, 12, 29, 1, 4)
    provider = _queue(db_session, monkeypatch, _isolated_test_redis, now)
    db_session.add(_story(1, now, body="Sales -3%"))
    db_session.commit()
    provider.complete.return_value = '{"t1":"新闻","b1":"销售额3%"}'
    result = bt.run_batch()
    assert result["titles"] == result["body_number_errors"] == 1 and result["bodies"] == 0
    assert bt.run_batch()["written"] == 0 and provider.complete.call_count == 1
    assert db_session.get(bt.N, 1).translated_zh is None


@pytest.mark.parametrize("stale", [True, False])
def test_reserve_tracks_source_and_skips_duplicates(
    db_session, monkeypatch, _isolated_test_redis, stale
):
    now = datetime(2026, 12, 29, 1, 3)
    provider = _queue(db_session, monkeypatch, _isolated_test_redis, now)
    db_session.add_all(
        [
            _story(1, now, title_zh="标题", full_content="Full body"),
            _story(2, now, title_zh="标题", body="Short"),
            _story(
                3,
                now,
                title_zh="标题",
                summary="Teaser",
                ai_cleanup_status="failed",
                full_content="Ineligible",
            ),
            _story(4, now),
            _story(5, now, duplicate_of=1, full_content="Repeated"),
            _story(
                6,
                now - timedelta(hours=2),
                title_zh="标题",
                full_content="New body",
                full_content_fetched_at=now,
                translated_zh="旧文",
                translation_generated_at=now - timedelta(minutes=2) if stale else now,
            ),
        ]
    )
    db_session.commit()
    provider.complete.side_effect = lambda raw, **_: json.dumps(
        dict.fromkeys(json.loads(raw), "新闻内容")
    )
    result = bt.run_batch()
    sent = json.loads(provider.complete.call_args.args[0])
    assert provider.complete.call_count == 1
    assert list(sent)[0] == ("b6" if stale else "b1")
    assert "b5" not in sent and "t5" not in sent
    assert sent["b3"] == "Teaser"
    assert result["stale_refreshed"] == int(stale)
    assert result["full_field_written"] == 1 + int(stale)
    assert result["source_body_written"] == result["excerpt_written"] == 1
    assert result["bodies"] == 3 + int(stale)


@pytest.mark.parametrize("bad", ["{", '{"t1":"甲","t1":"乙"}', '{"unexpected":"意外字段"}'])
def test_invalid_envelope_rotates_rows_but_not_the_same_payload(
    db_session, monkeypatch, _isolated_test_redis, bad
):
    cache = _isolated_test_redis
    if cache is None:
        pytest.skip("needs isolated Redis")
    now = datetime(2026, 12, 29, 1, 4)
    provider = _queue(db_session, monkeypatch, cache, now)
    db_session.add_all(_story(i, now) for i in (1, 2))
    db_session.commit()
    provider.complete.return_value = bad
    result = bt.run_batch()
    assert result["invalid_response"] == 1 and result["written"] == 0
    assert result["fields_missing"] == 2
    assert 898 <= cache.ttl(bt.PREFIX + "1") <= 900
    keys = [bt.PREFIX + str(i) for i in (1, 2)]
    cache.delete(*keys)
    assert bt.run_batch()["skip_reason"] == "repeated_invalid_batch"
    assert provider.complete.call_count == 1
    cache.delete(*keys)
    db_session.add(_story(3, now))
    db_session.commit()
    provider.complete.return_value = '{"t1":"甲","t2":"乙","t3":"丙"}'
    assert bt.run_batch()["titles"] == 3
    assert provider.complete.call_count == 2


def test_uses_longer_feed_without_translating_title_echo_as_body(
    db_session, monkeypatch, _isolated_test_redis
):
    if _isolated_test_redis is None:
        pytest.skip("needs isolated Redis")
    now = datetime(2026, 12, 31, 1, 3)
    provider = _queue(db_session, monkeypatch, _isolated_test_redis, now)
    longer = "Sales rose. Correction: figures refer to projected sales."
    db_session.add_all(
        [
            _story(1, now, full_content="Sales rose.", body=longer, title_zh="新闻"),
            _story(2, now, full_content="News", body="News", summary="News"),
            _story(3, now, full_content="A real filing.", body=longer, title_zh="标题"),
            _story(4, now, body="News", summary="Other evidence", title_zh="消息"),
        ]
    )
    db_session.commit()
    provider.complete.side_effect = lambda raw, **_: json.dumps(
        dict.fromkeys(json.loads(raw), "相关内容")
    )
    result = bt.run_batch()
    provider.complete.assert_called_once()
    submitted = json.loads(provider.complete.call_args.args[0])
    assert submitted == {"b1": longer, "t2": "News", "b3": "A real filing.", "b4": "Other evidence"}
    assert result["source_body_written"] == result["longer_feed_written"] == 1
    assert result["full_field_written"] == result["excerpt_written"] == 1
    assert db_session.get(bt.N, 2).translated_zh is None
    assert db_session.get(bt.N, 1).full_content == "Sales rose."


@pytest.mark.parametrize(
    ("full", "body", "status", "expected", "tier"),
    [
        (" News ", "News", None, None, "none"),
        (" Intro ", "  Intro more. ", None, "  Intro more. ", "source_body"),
        ("Intro", "Another story.", None, "Intro", "full_field"),
        ("Intro", "Intro", "cleaned", "Intro", "full_field"),
        ("Intro", "Intro more", "failed", "Intro more", "source_body"),
    ],
)
def test_manual_and_background_translation_agree(full, body, status, expected, tier):
    row = bt.N(
        title="News",
        body=body,
        summary="News",
        source="wire",
        full_content=full,
        ai_cleanup_status=status,
    )
    assert bt.translation_source(row) == expected
    assert bt.source(row) == (expected or "").strip()
    assert bt._source_tier(row) == tier
    row.source = next(iter(bt.LINK_ONLY_SOURCES))
    assert bt.translation_source(row) is None and bt.source(row) == ""


def test_numeric_recovery_commits_only_approved_fields(
    db_session, monkeypatch, _isolated_test_redis
):
    from app.services.news import translation_recovery as rec
    now = datetime(2026, 12, 29, 1, 4)
    provider = _queue(db_session, monkeypatch, _isolated_test_redis, now)
    provider.model = "first"
    monkeypatch.setenv("NEWS_TRANSLATION_RECOVERY", "1")
    monkeypatch.setattr(bt.trial, "workflows", lambda: True)
    monkeypatch.setattr(bt.trial, "deferred", lambda: False)
    for i, (source, rating) in enumerate(
        [("Sales -3%", 4), ("Oil +8%", 4), ("Q3 sales", 1), ("No numbers", None)], 1
    ):
        row = _story(i, now, importance=rating)
        row.title = source
        db_session.add(row)
    db_session.commit()
    provider.complete.return_value = '{"t1":"销售额3%","t2":"油价上涨8%","t3":"第三季度销售额","t4":"无数字"}'
    repair = Mock(model="first", is_available=True)
    verify = Mock(model="second", is_available=True)
    repair.complete.return_value = '{"t1":"销售额变动-3%"}'
    verify.complete.return_value = '{"t1":true,"t2":false}'
    monkeypatch.setattr(rec, "MiniMaxProvider", lambda translation_stage, **kw:
                        repair if translation_stage=="repair" else verify)
    result = bt.run_batch()
    assert result["titles"] == result["written"] == 3
    assert result["first_titles"] == 1 and result["first_numeric_rejected"] == 3
    assert result["repair_saved"] == result["semantic_saved"] == 1
    assert result["verify_saved"] == result["verify_veto"] == result["rejected_numbers"] == 1
    assert result["recovery_titles"] == 2
    assert db_session.get(bt.N, 1).title_zh == "销售额变动-3%"
    assert db_session.get(bt.N, 2).title_zh is None
    assert db_session.get(bt.N, 3).title_zh == "第三季度销售额"
    assert db_session.get(bt.N, 4).title_zh == "无数字"
    assert "销售额" not in str(result)
