"""Frozen, public-only histories. No generation, dispatch or private research access."""

import json
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import event

from app.models.digest import OpportunityEdition
from scripts.audit_observer_memory import audit

START = date(2026, 12, 27)
AS_OF = datetime(2027, 2, 1, tzinfo=UTC)


def put(db, index, **overrides):
    day = START + timedelta(weeks=index)
    desk = {
        "state": "pass",
        "question": "同一判断？",
        "risk": "是否缺乏证据",
        "quote": "芯片事件",
        "finding": "首周判断",
        "items": [
            {
                "id": index + 1,
                "title": "芯片事件",
                "source": "press",
                "date": f"{day - timedelta(days=1)}T00:00:00Z",
            }
        ],
        **overrides,
    }
    row = OpportunityEdition(
        period="field",
        cutoff=day,
        payload={"cutoff": str(day), "desks": {"chips": desk}},
        created_at=datetime.combine(day, datetime.min.time(), UTC),
    )
    db.add(row)
    db.flush()
    return row


def test_continuous_title_memory_and_no_pseudo_verdict(db_session):
    db = db_session
    put(db, 0)
    put(db, 1, state="unchanged", finding=None)
    put(
        db,
        2,
        finding="新一周的观察",
        items=[
            {"id": 3, "title": "芯片事件！", "source": "second", "date": "2027-01-06T12:00:00Z"},
            {"id": 4, "title": "芯片事件进展", "source": "press", "date": "2027-01-07T12:00:00Z"},
        ],
    )
    put(db, 3, state="pending", finding="private")
    put(db, 4, previous={"cutoff": "2027-01-17", "finding": "private"})
    result = audit(db, AS_OF)
    trace = result["desks"]["chips"]
    assert trace[0]["trajectory"] == "first_observed" and trace[0]["source_article_id"] == 1
    assert trace[1]["trajectory"] == "same_titles" and not trace[1]["new_title_candidates"]
    assert trace[2]["trajectory"] == "wording_changed" and trace[2]["new_title_candidates"] == 1
    assert trace[2]["baseline"] == str(START) and "source_article_id" not in trace[2]
    assert trace[3]["last_verified"] == "2027-01-10"
    assert trace[4]["trajectory"] == "first_observed"
    raw = json.dumps(result, ensure_ascii=False)
    assert "private" not in raw and "判断" not in raw and "芯片事件" not in raw


def test_scope_gaps_and_future_article(db_session):
    put(db_session, 0)
    put(db_session, 1, question="另一个研究问题")
    put(db_session, 3)
    put(
        db_session,
        4,
        items=[{"id": 1, "source": "press", "title": "芯片事件", "date": "2027-01-23T16:00:00Z"}],
    )
    trace = audit(db_session, AS_OF)["desks"]["chips"]
    assert trace[1]["break"] == "scope_changed" and trace[2]["break"] == "missing_period"
    assert trace[3]["state"] == "unavailable" and "source_article_id" not in trace[3]


def test_as_of_versions_and_read_only(db_session):
    db = db_session
    put(db, 0, quote="找不到的原题")
    for period, status, hour in [
        ("week", "held", 1),
        ("week_v2", "pending", 3),
        ("private", "passed", 0),
    ]:
        db.add(
            OpportunityEdition(
                period=period,
                cutoff=START,
                created_at=datetime(2026, 12, 27, hour, tzinfo=UTC),
                payload={"review": {"status": status}, "summary": "private", "topics": [{}]},
            )
        )
    db.flush()
    statements = []

    def capture(*args):
        statements.append(args[2].strip().split()[0].upper())

    event.listen(db.bind, "before_cursor_execute", capture)
    try:
        early = audit(db, datetime(2026, 12, 27, 2, tzinfo=UTC))
        assert len(early["radar"]) == 1 and early["radar"][0]["verdict"] == "held"
        now = audit(db, AS_OF)
        assert [r["verdict"] for r in now["radar"]] == ["held", "pending"]
        assert all(r["release"] == "not_cleared" for r in now["radar"])
        assert now["desks"]["chips"][0]["state"] == "unanchored"
        assert "private" not in json.dumps(now)
        with pytest.raises(ValueError, match="timezone"):
            audit(db, datetime(2026, 12, 31))
        assert set(statements) == {"SELECT"}
    finally:
        event.remove(db.bind, "before_cursor_execute", capture)
