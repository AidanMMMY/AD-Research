"""Counterfactual overlaps never count as real requests or confirmed skips."""

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

from app.models.etl import ETLLog
from scripts.audit_rating_schedule import RATING, SUMMARY, TRANSLATION, audit


def test_replay_counts_overlaps_once_and_does_not_serialize_events(db_session):
    now = datetime(2026, 12, 27, 4, 0, 35, tzinfo=UTC)
    start = now.replace(second=0) - timedelta(hours=1)
    for name, offset, seconds in (
        (TRANSLATION, 37, 15),
        (TRANSLATION, 97, 15),  # Covered by gateway cooldown.
        (TRANSLATION, 98, 12),  # Same minute; not extra evidence.
        (SUMMARY, 130, 10),
        (SUMMARY, 167, 2),  # Ends just before the fractional registered phase.
        (TRANSLATION, 3601, 15),  # Current partial minute.
    ):
        at = start + timedelta(seconds=offset)
        db_session.add(
            ETLLog(
                job_name=name,
                status="success",
                start_time=at,
                end_time=at + timedelta(seconds=seconds),
                records_count=1,
            )
        )
    db_session.commit()
    redis = Mock()
    begin = int(start.timestamp())
    redis.lrange.return_value = [
        json.dumps({"finished": begin + 97, "cooldown": 30, "kind": "news_translate"}),
        json.dumps({"at": begin, "kind": "rating", "extra": "private details"}),
        json.dumps({"at": begin + 3600, "kind": "rating"}),
    ]
    jobs = [{"id": RATING, "next_run_time": "2026-12-27T12:00:49.130645+08:00"}]
    result = audit(db_session, redis, jobs, now, 10)
    hour = result["1h"]
    assert hour["rating_calls"] == 1 and hour["translation_minutes_seen"] == 2
    assert hour["registered"] == {
        "cooldown": 1,
        "translation": 1,
        "summary": 0,
        "no_overlap_seen": 58,
    }
    assert hour["comparison"] == {
        "cooldown": 0,
        "translation": 0,
        "summary": 1,
        "no_overlap_seen": 59,
    }
    assert sum(result["3h"]["comparison"].values()) == 180
    assert "private details" not in json.dumps(result)


def test_missing_phase_and_history_are_visible(db_session):
    redis = Mock()
    redis.lrange.return_value = []
    result = audit(db_session, redis, [], datetime.now(UTC), 10)
    assert result["event_rows"] == 0 and result["registered_second"] is None
    assert result["1h"]["registered"] is None
    assert result["3h"]["translation_minutes_seen"] == 0
