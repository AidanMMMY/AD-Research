"""Compare a committed synthetic prefix against the frozen source and read-only audit."""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import event

from app.services import ashare_archive as archive
from app.tests.test_ashare_archive import CODE, FIRST, pilot  # noqa: F401
from scripts.audit_archive_receipts import audit

BOUNDARY = datetime(2026, 12, 31, 16, tzinfo=UTC)
DAY = date(2027, 1, 1)


@pytest.fixture
def receipt(request, monkeypatch):
    sessions, _ = request.getfixturevalue("pilot")
    # The pilot fixture serves synthetic rows only.
    assert archive.run_next()["status"] == "done"
    monkeypatch.setattr(archive, "fetch", lambda *_: pytest.fail("upstream"))
    monkeypatch.setattr(archive, "publish", lambda *_: pytest.fail("write"))
    with sessions.begin() as db:
        row = db.get(archive.Batch, archive.PILOT)
        row.started = BOUNDARY
        row.finished = BOUNDARY + timedelta(seconds=11)
        db.flush()
        yield db, row


def test_source_verified_at_exact_day_boundary(receipt):
    db, _ = receipt
    queries = []

    def observe(*args):
        queries.append(args[2].strip().split()[0])

    event.listen(db.bind, "before_cursor_execute", observe)
    try:
        assert not audit(db, DAY - timedelta(days=1))["records"]
        report = audit(db, DAY)
        assert report == audit(db, DAY)
        assert not audit(db, DAY + timedelta(days=1))["records"]
        assert set(queries) == {"SELECT"}
        (record,) = report["records"]
        assert record["checked_funds"] == record["checked_bars"] == record["history_inserted"] == 1
        assert not any(record["mismatches"].values())
        with pytest.raises(ValueError, match="limit"):
            audit(db, DAY, 13)
    finally:
        event.remove(db.bind, "before_cursor_execute", observe)


def test_archive_drift_is_not_silently_counted(receipt):
    db, _ = receipt
    db.get(archive.Factor, (CODE, FIRST)).source = "unknown"
    db.get(archive.Bar, (CODE, FIRST)).pre_close = 9
    db.get(archive.Fundamental, (CODE, FIRST)).pb = 9
    db.flush()
    (record,) = audit(db, DAY)["records"]
    assert record["mismatches"] == {
        "bar_rows": 1,
        "factor_rows": 1,
        "fund_rows": 1,
        "fund_price_rows": 1,
    }


def test_invalid_snapshot_and_uncommitted_do_not_count(receipt):
    db, row = receipt
    row.sha256 = "not-matching"
    db.flush()
    (record,) = audit(db, DAY)["records"]
    assert "unverified" in record and "checked_funds" not in record
    row.state = "running"
    db.flush()
    (record,) = audit(db, DAY)["records"]
    assert record["unverified"] == "no_committed_receipt"


def test_sparse_patch_and_postcommit_drift(receipt):
    db, row = receipt
    row.receipt = {
        **row.receipt,
        "funds": 0,
        "fund_days": [],
        "patches": 1,
        "patch_days": {str(FIRST): ["pb"]},
    }
    value = db.get(archive.Fundamental, (CODE, FIRST))
    value.pe = 22
    db.flush()
    (record,) = audit(db, DAY)["records"]
    assert record["checked_patches"] == record["patch_fields"] == 1
    assert record["mismatches"]["fund_rows"] == 0
    value.pb = 4
    db.flush()
    assert audit(db, DAY)["records"][0]["mismatches"]["fund_rows"] == 1
    row.receipt = {**row.receipt, "patch_days": {str(FIRST): ["pe_ttm"]}}
    db.flush()
    assert "unverified" in audit(db, DAY)["records"][0]
