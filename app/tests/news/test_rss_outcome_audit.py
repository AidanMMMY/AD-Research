"""Poll evidence stays separate from missing telemetry, deferrals and insertions."""

import json
from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.models.etl import ETLLog
from scripts import audit_rss_outcomes as audit

NOW = datetime(2026, 12, 27, 11, tzinfo=timezone(timedelta(hours=8)))


@pytest.fixture()
def record(db_session, monkeypatch):
    monkeypatch.setattr(
        audit,
        "GLOBAL_RSS_BATCHES",
        {"a": [("test", "name", "secret_url", "it", "global")], "b": []},
    )

    def save(minutes, outcome, *, end=1, status="success"):
        at = NOW.astimezone(UTC) - timedelta(minutes=minutes)
        db_session.add(
            ETLLog(
                job_name="news_global_rss_a_60m",
                start_time=at,
                end_time=at + timedelta(minutes=end) if end is not None else None,
                status=status,
                extra_data={"feed_outcomes": {"global_test": outcome}},
                error_msg="secret_error",
            )
        )
        db_session.flush()

    return save


def test_no_match_is_not_one_reason(db_session, record):
    for minutes, diagnostics in [
        (180, {"sampled": 10, "older": 10}),
        (120, {"sampled": 8, "older": 7, "origin_mismatch": 1, "secret_key": 9}),
        (60, {"sampled": True, "older": 1}),
        (3, None),
    ]:
        record(minutes, {"status": "no_match", "diagnostics": diagnostics})
    result = audit.audit(db_session, NOW)
    row = result["feeds"]["global_test"]
    assert row["outcomes"] == {"no_match": 4}
    assert row["no_match"] == {"older_only": 1, "other_or_mixed": 1, "unknown": 2}
    assert row["diagnostics"] == {"sampled": 18, "older": 17, "origin_mismatch": 1}
    assert row["written_rows"] is None
    assert result["batches"]["a"]["under_hour"] == 1
    assert result["batches"]["b"]["min_gap_seconds"] is None
    assert "secret" not in json.dumps(result)


def test_active_run_and_legacy_rows_do_not_mask_last_result(db_session, record):
    record(181, {"status": "http_429"})
    record(179, {"status": "http_429"})
    record(121, {"status": "cooldown"})
    record(95, {"status": "candidates", "candidates": 3, "written": 0})
    record(72, {"status": "candidates", "candidates": 2, "written": 1})
    record(60, {"status": "secret_raw_message"})
    record(52, None, status="failed")
    record(25, {"status": "http_403"}, end=None, status="running")
    record(7, {"status": "http_403"}, end=8)
    record(0, {"status": "http_403"})
    result = audit.audit(db_session, NOW)
    row = result["feeds"]["global_test"]
    assert row["outcomes"] == {"http_429": 1, "cooldown": 1, "candidates": 2}
    assert row["latest"] == "candidates"
    assert row["missing"] == 2
    assert row["candidate_rows"] == 5 and row["written_rows"] == 1
    assert row["no_insert_polls"] == 1
    assert result["batches"]["a"]["unfinished"] == 2
    assert result["batches"]["a"]["starts"] == 8
    assert "secret" not in json.dumps(result)


def test_limits_and_corrupt_totals(db_session, record):
    for hours in (False, 0, 25, 1.5):
        with pytest.raises(ValueError):
            audit.audit(db_session, NOW, hours=hours)
    with pytest.raises(ValueError):
        audit.audit(db_session, NOW.replace(tzinfo=None))
    record(10, {"status": "candidates", "candidates": False, "written": -1})
    record(6, {"status": "candidates", "candidates": 1, "written": 3})
    row = audit.audit(db_session, NOW)["feeds"]["global_test"]
    assert row["unknown_counts"] == 2
    assert row["candidate_rows"] is None and row["written_rows"] is None
    assert row["no_insert_polls"] == 0
