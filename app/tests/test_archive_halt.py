from copy import deepcopy
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import event

from app.services import ashare_archive as a
from app.tests.test_ashare_archive import ANCHOR, CODE, FIRST, pilot  # noqa: F401
from scripts.audit_archive_halt import audit_halt

RESUME = date(2010, 1, 11)
NOW = datetime(2027, 1, 1, tzinfo=UTC)


@pytest.fixture
def slices(request, monkeypatch):
    sessions, raw = request.getfixturevalue("pilot")
    monkeypatch.setattr(a, "fetch", lambda *_: pytest.fail("external request"))
    monkeypatch.setattr(a, "publish", lambda *_: pytest.fail("publish"))
    with sessions.begin() as db:
        db.get(a.Bar, (CODE, ANCHOR)).trade_date = RESUME
        left = db.get(a.Batch, a.PILOT)
        right = a.Batch(
            batch=CODE + ":2010",
            code=CODE,
            start=FIRST + timedelta(days=1),
            end=RESUME,
            available=NOW,
            priority=1,
            listed=left.listed,
        )
        db.add(right)
        later = deepcopy(raw)
        for key in ("adj_factor", "daily", "daily_basic"):
            raw[key].pop()
            later[key].pop(0)
            later[key][0]["trade_date"] = "20100111"
        raw["suspend_d"] = [
            {"ts_code": CODE, "trade_date": "20100104", "suspend_type": "S", "suspend_timing": None}
        ]
        later["suspend_d"] = deepcopy(raw["suspend_d"])
        later["trade_cal"] = raw["trade_cal"][1:] + [
            {
                "exchange": "SSE",
                "cal_date": (RESUME + timedelta(days=i)).strftime("%Y%m%d"),
                "is_open": int(i == 0),
            }
            for i in range(-2, 9)
        ]
        for job, payload in ((left, raw), (right, later)):
            a.freeze(job, payload, NOW)
            job.finished = NOW
            job.state = "partial"
        db.flush()
        yield db, left, right, later


def test_readonly_cross_year_halt(slices):
    db, left, right, _ = slices
    operations = []

    def observe(*args):
        operations.append(args[2].strip().split()[0])

    event.listen(db.bind, "before_cursor_execute", observe)
    try:
        report = audit_halt(db, left.batch, right.batch)
        assert report == audit_halt(db, left.batch, right.batch)
        assert set(operations) == {"SELECT"}
        assert report["overlap"]["trade_cal"] == 8
        assert report["halted_sessions"] == 1
        assert report["anchor"] == str(RESUME)
        assert report["digests"] == [left.sha256, right.sha256]
    finally:
        event.remove(db.bind, "before_cursor_execute", observe)


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("hash", "snapshot_digest"),
        ("status", "not_committed"),
        ("identity", "nonadjacent_slices"),
        ("drift", "overlap_mismatch:suspend_d"),
        ("missing", "missing_open_days"),
        ("factor", "anchor_conflict"),
        ("bar", "right_anchor_mismatch"),
    ],
)
def test_incomplete_or_conflicting_evidence(slices, case, reason):
    db, left, right, later = slices
    if case == "hash":
        left.sha256 = "altered"
    elif case == "status":
        right.state = "running"
    elif case == "identity":
        right.code = "600001.SH"
    elif case == "drift":
        later["suspend_d"][0]["suspend_timing"] = ""
        a.freeze(right, later, NOW)
    elif case == "missing":
        later["suspend_d"].clear()
        a.freeze(right, later, NOW)
    elif case == "factor":
        db.add(a.Factor(etf_code=CODE, trade_date=RESUME, adj_factor=1))
    elif case == "bar":
        db.get(a.Bar, (CODE, RESUME)).pre_close = 8
    db.flush()
    with pytest.raises(ValueError, match=reason):
        audit_halt(db, left.batch, right.batch)
