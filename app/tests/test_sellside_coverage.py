"""Verify counts against the production collector's time boundary, with no content output."""

import json
from datetime import UTC, date, datetime, timedelta

import pytest

from app.models.etl import ETLLog
from app.models.research_report import ResearchReport
from app.services.digest.collector import DigestDataCollector
from app.services.digest.context import DigestContext
from scripts.audit_sellside_coverage import audit

DAY = date(2026, 12, 27)
CUTOFF = datetime(2026, 12, 26, 22, 30, tzinfo=UTC)
EARLY = CUTOFF - timedelta(hours=4)


def add_report(db, name, *, created=EARLY, fetched=EARLY, published=DAY, **kwargs):
    db.add(
        ResearchReport(
            ts_code="SAMPLE",
            name="private",
            title=name,
            org_name="private",
            publish_date=published,
            created_at=created,
            fetched_at=fetched,
            **kwargs,
        )
    )


def test_empty_coverage_before_morning_cutoff(db_session):
    result = audit(db_session, EARLY)
    assert result["shanghai_day"] == "2026-12-27"
    assert result["latest_publish_day"] is None
    assert result["last_30_mornings"]["through"] == "2026-12-26"
    assert result["last_30_mornings"]["hits"] == 0
    assert result["last_completed_collection"] is None
    with pytest.raises(ValueError):
        audit(db_session, EARLY.replace(tzinfo=None))


def test_sellside_current_batch_distinct_from_first_seen_and_guide(db_session):
    add_report(db_session, "early")
    add_report(db_session, "late", created=CUTOFF, fetched=CUTOFF, summary="private")
    add_report(db_session, "refresh", fetched=CUTOFF, summary=" \t　")
    add_report(db_session, "cap", summary_attempts=3)
    add_report(db_session, "history", published=date(2019, 1, 1))
    db_session.add(
        ETLLog(
            job_name="research_reports_daily",
            status="partial",
            records_count=91,
            end_time=EARLY,
            error_msg="private",
            extra_data={
                "symbols": {"attempted": 4, "failed": 1, "empty": False, "data": "private"}
            },
        )
    )
    db_session.add(ETLLog(job_name="research_reports_daily", status="running"))
    db_session.commit()

    result = audit(db_session, CUTOFF)
    assert result["last_completed_collection"] == {
        "end_utc": EARLY.isoformat(),
        "status": "partial",
        "upserts": 91,
        "attempted": 4,
        "failed": 1,
        "empty": None,
    }
    assert result["first_seen_today"] == {"rows": 5, "published_today": 4}
    assert result["published_today"] == {"pending": 1, "blank": 1, "guided": 1, "exhausted": 1}
    assert result["last_30_mornings"] == {
        "through": "2026-12-27",
        "days_with_hits": 1,
        "days_with_eligible": 1,
        "hits": 4,
        "first_seen_late": 1,
        "version_late": 1,
        "eligible": 2,
    }
    assert "private" not in json.dumps(result)
    start, end = DigestDataCollector.compute_window(DAY)
    ctx = DigestContext(report_date=DAY, window_start=start, window_end=end)
    DigestDataCollector(db_session)._collect_sellside(ctx)
    assert result["last_30_mornings"]["eligible"] == len(ctx.sellside)


def test_one_old_publication_can_span_two_windows_without_double_counting_arrivals(db_session):
    add_report(db_session, "yesterday", published=DAY - timedelta(days=1))
    db_session.add(
        ETLLog(
            job_name="research_reports_daily",
            status="opaque",
            end_time=EARLY,
            extra_data=["private"],
        )
    )
    db_session.commit()
    result = audit(db_session, CUTOFF)
    assert result["first_seen_today"] == {"rows": 1, "published_today": 0}
    assert result["last_completed_collection"]["attempted"] is None
    assert result["last_completed_collection"]["status"] == "other"
    assert result["last_30_mornings"]["days_with_hits"] == 2
    assert result["last_30_mornings"]["first_seen_late"] == 1
    assert result["last_30_mornings"]["eligible"] == 1
