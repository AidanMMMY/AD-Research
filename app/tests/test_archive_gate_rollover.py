"""Reproduce Dec 31 controls on isolated SQLite. No runner, upstream calls, or live locks."""

from datetime import UTC, date, datetime, timedelta
from unittest.mock import Mock

import pytest
from sqlalchemy import event

from app.services import ashare_archive as archive
from scripts.audit_archive_gate import GIB, observations

DAY = datetime(2026, 12, 30, 16, tzinfo=UTC)
NEXT = DAY + timedelta(days=1)
KEY = "000099.SZ:2020"


@pytest.fixture
def gated(db_session, monkeypatch):
    db = db_session
    monkeypatch.setattr(archive, "fetch", lambda *_: pytest.fail("upstream"))
    db.add(
        archive.Batch(
            batch=archive.CONTROL,
            code="-",
            priority=-1,
            state="active",
            available=DAY,
            receipt={"database_bytes": 0, "runs": 12, "day": DAY.isoformat()},
        )
    )
    for idx, state in enumerate(["done"] * 5 + ["partial"] * 5 + ["held"]):
        db.add(
            archive.Batch(
                batch=f"sample{idx}",
                code="000001.SZ",
                priority=1,
                state=state,
                started=DAY + timedelta(hours=10, minutes=idx),
                attempts=2 if idx == 5 else 1,
                available=DAY,
                receipt={"bars": 5, "history": 4, "funds": 3, "patches": 2},
            )
        )
    db.add(
        archive.Batch(
            batch=KEY,
            code="000099.SZ",
            start=date(2020, 1, 1),
            end=archive.CUTOFF,
            priority=2,
            state="queued",
            available=DAY,
        )
    )
    db.commit()
    return db


def test_midnight_resets_only_claims_then_threshold_rechecked_each_tick(gated):
    db = gated
    client = Mock()
    client.exists.return_value = 0
    assert archive._claim(db, NEXT - timedelta(seconds=1)) == {"status": "daily_limit"}
    for count in (5, 6, 7, 8):
        if count > 5:
            db.get(archive.Batch, f"sample{count-1}").state = "done"
            db.flush()
        view = observations(db, client, NEXT, 14 * GIB)
        assert view["today_claims"] == 0
        assert view["current_ceiling"] == (12 if count < 8 else 144)
        assert view["additional_done_to_144"] == 8 - count
    ctrl = db.get(archive.Batch, archive.CONTROL)
    # Partial receipts never promote the runner to the next ceiling.
    db.get(archive.Batch, "sample7").state = "partial"
    ctrl.receipt = {**ctrl.receipt, "day": NEXT.isoformat()}
    db.flush()
    assert archive._claim(db, NEXT) == {"status": "daily_limit"}
    db.get(archive.Batch, "sample7").state = "done"
    ctrl.receipt = {**ctrl.receipt, "runs": 143}
    db.flush()
    assert archive._claim(db, NEXT)[0] == KEY
    db.get(archive.Batch, KEY).state = "done"
    db.flush()
    assert archive._claim(db, NEXT + timedelta(minutes=5)) == {"status": "daily_limit"}
    assert ctrl.receipt["runs"] == 144


def test_snapshot_resume_fenced_across_midnight(gated):
    db = gated
    row = db.get(archive.Batch, KEY)
    row.state = "running"
    row.attempts = 1
    row.started = NEXT - timedelta(minutes=7)
    archive.freeze(row, {"sample": "frozen"}, row.started)
    digest = row.sha256
    db.flush()
    assert archive._claim(db, NEXT + timedelta(minutes=3)) == {"status": "busy"}
    claim = archive._claim(db, NEXT + timedelta(minutes=8))
    assert claim[:2] == (KEY, 2) and claim[-1] is True and row.sha256 == digest
    with pytest.raises(ValueError, match="lease_changed"):
        archive._owned(db, KEY, 1)
    assert db.get(archive.Batch, archive.CONTROL).receipt["runs"] == 1
    row.attempts = 3
    db.flush()
    assert archive._claim(db, NEXT + timedelta(minutes=23)) == {"status": "empty"}
    assert row.state == "held" and row.receipt == {"reason": "lease_expired"}


def test_cooldown_and_capacity_persist_across_midnight(gated, monkeypatch):
    db = gated
    ctrl = db.get(archive.Batch, archive.CONTROL)
    ctrl.available = NEXT + timedelta(minutes=30)
    db.flush()
    assert archive._claim(db, NEXT) == {"status": "cooldown"}
    monkeypatch.setattr(archive, "_size", lambda _: 7 * GIB)
    assert archive._claim(db, NEXT) == {"status": "capacity"}
    db.flush()
    assert archive._claim(db, NEXT + timedelta(days=1)) == {"status": "inactive"}
    assert ctrl.state == "capacity" and ctrl.receipt["day"] == DAY.isoformat()


def test_observer_only_reads_and_replays_boundary(gated):
    db = gated
    statements = []

    def capture(*args):
        statements.append(args[2].strip().split()[0].upper())

    event.listen(db.bind, "before_cursor_execute", capture)
    client = Mock()
    client.exists.side_effect = lambda *keys: int(
        "ad_research:indicator:a_share:2026-12-31:fh=False" in keys
    )
    try:
        before = observations(db, client, NEXT - timedelta(seconds=1), 14 * GIB - 1)
        after = observations(db, client, NEXT, 14 * GIB)
        assert before["today_claims"] == 12 and before["current_ceiling"] == 12
        assert set(before["blockers_observed"]) == {"attempt_limit", "free_disk", "indicator"}
        assert after["blockers_observed"] == ["indicator"] and after["today_claims"] == 0
        assert after["all_receipts"] == {
            "lifetime_attempts": 12,
            "bars": 50,
            "history": 40,
            "funds": 30,
            "patches": 20,
        }
        assert set(statements) == {"SELECT"}
        assert {c[0] for c in client.method_calls} == {"exists"}
    finally:
        event.remove(db.bind, "before_cursor_execute", capture)


def test_five_held_across_midnight_pauses_before_another_claim(gated):
    db = gated
    for n in range(6, 11):
        db.get(archive.Batch, f"sample{n}").state = "held"
    db.flush()
    client = Mock()
    client.exists.return_value = 0
    assert observations(db, client, NEXT, 14 * GIB)["blockers_observed"] == ["review_required"]
    assert archive._claim(db, NEXT) == {"status": "review"}
    assert db.get(archive.Batch, KEY).attempts == 0
    assert db.get(archive.Batch, archive.CONTROL).state == "review"


def test_eighth_completion_unlocks_within_same_shanghai_day(gated):
    db = gated
    # 7 complete / 3 partial / 1 held. The 12th attempt finishes cleanly.
    for idx in (5, 6):
        db.get(archive.Batch, f"sample{idx}").state = "done"
    ctrl = db.get(archive.Batch, archive.CONTROL)
    ctrl.receipt = {**ctrl.receipt, "runs": 11, "day": NEXT.isoformat()}
    db.flush()
    assert archive._claim(db, NEXT)[0] == KEY
    assert ctrl.receipt["runs"] == 12
    db.get(archive.Batch, KEY).state = "done"
    second = archive.Batch(
        batch="000098.SZ:2020",
        code="000098.SZ",
        start=date(2020, 1, 1),
        end=archive.CUTOFF,
        priority=2,
        state="queued",
        available=DAY,
    )
    db.add(second)
    db.flush()
    assert archive._claim(db, NEXT + timedelta(minutes=5))[0] == second.batch
    assert ctrl.receipt["runs"] == 13
