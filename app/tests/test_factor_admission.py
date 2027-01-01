"""Offline seam diagnostics, and optional read-only input for a private Moutai replay."""

import os
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import event, select

from scripts import audit_factor_admission as a
from scripts import moutai_factor_repair as m


def test_cosco_edges_fail_if_matching_only_the_inner_dates():
    # Only the two historical guard pairs. Never infer intervening quotations.
    for first, second, dates, old_factor, new_factor, expected in [
        ("20.08", "18.56", (a.LEFT, a.START), "1.7590", "1.7595", a.START),
        ("11.34", "11.62", (a.END, a.RIGHT), "1.8546", "1.8543", a.END),
    ]:
        raw_pct = ((Decimal(second) / Decimal(first) - 1) * 100).quantize(Decimal("0.0001"))
        rows = [
            SimpleNamespace(
                trade_date=d, close=Decimal(px), adj_factor=Decimal(old_factor), change_pct=raw_pct
            )
            for d, px in zip(dates, (first, second), strict=True)
        ]
        assert a._joins(rows, {}) == []
        (bad,) = a._joins(rows, {expected: Decimal(new_factor)})
        assert bad == (str(dates[-1]), "0.026252" if expected == a.START else "0.016614")
        assert Decimal(bad[1]) > a.EDGE


@pytest.fixture
def candidate(db_session):
    db = db_session
    code = "600999.SH"
    db.add(
        a.Instrument(
            code=code, name="中远海能", instrument_type="STOCK", market="A股", status="active"
        )
    )
    db.flush()
    for day in (a.LEFT, a.START, a.END, a.RIGHT):
        db.add(
            a.Bar(
                etf_code=code,
                trade_date=day,
                adj_factor=2 if day in a.GUARDS else 1,
                open=100,
                low=100,
                high=100,
                close=100,
                pre_close=100,
                change_pct=0,
            )
        )
    db.add(a.ETFIndicator(etf_code=code, trade_date=a.START))
    db.commit()
    return db, code


def test_no_approval_without_archive_or_persistent_quarantine(candidate):
    db, code = candidate
    queries = []

    def statement(*args):
        queries.append(args[2].strip().split()[0])

    event.listen(db.bind, "before_cursor_execute", statement)
    try:
        result = a.audit(db, code)
        assert result == a.audit(db, code)
        assert not result["write_allowed"]
        assert set(result["blockers"]) == {
            "no_frozen_source",
            "incomplete_warmup",
            "indicator_quarantine_required",
            "downstream_not_checked",
        }
        assert set(queries) == {"SELECT"}
    finally:
        event.remove(db.bind, "before_cursor_execute", statement)


@pytest.mark.parametrize("drift", ["price", "missing", "edge", "factor", "none"])
def test_splice_preserves_guards(candidate, monkeypatch, drift):
    db, code = candidate
    source = {
        d: dict.fromkeys(a.RAW, 100) | {"adj_factor": Decimal("2"), "change_pct": 0}
        for d in (a.LEFT, a.START, a.END, a.RIGHT)
    }
    if drift == "price":
        source[a.START]["open"] = 101
    if drift == "missing":
        del source[a.RIGHT]
    if drift == "edge":
        source[a.LEFT]["adj_factor"] = Decimal("2.1")
    if drift == "factor":
        source[a.START]["adj_factor"] = Decimal("1.8")
    monkeypatch.setattr(a, "_source", lambda *_: source)
    db.add(
        a.Batch(batch=code + ":2020", code=code, priority=1, state="done", available=datetime.now())
    )
    db.commit()
    result = a.audit(db, code, downstream=True)
    assert not result["write_allowed"]
    assert result["before_bad_joins"] == 2
    if drift == "none":
        assert result["after_bad_joins"] == 0
        assert result["exposure"]["without_persistent_guard"] == 1
    else:
        assert {
            "price": "price_conflict",
            "missing": "quote_dates_drift",
            "edge": "outside_factor_review",
            "factor": "adjusted_return_mismatch",
        }[drift] in result["blockers"]


@pytest.mark.skipif(
    not os.environ.get("MOUTAI_FROZEN_DIR"), reason="Private frozen evidence is not distributed"
)
def test_moutai_real_pair_isolated_rollback(db_session):
    db = db_session
    assert db.get_bind().dialect.name == "sqlite" and db.get_bind().url.database in (
        None,
        "",
        ":memory:",
    )
    directory = Path(os.environ["MOUTAI_FROZEN_DIR"])
    raw = (directory / "source.json").read_bytes() + (directory / "daily.json").read_bytes()
    bars, factors = m.validate(raw)
    db.add(
        a.Instrument(
            code=m.CODE, name="贵州茅台", instrument_type="STOCK", market="A股", status="active"
        )
    )
    db.flush()
    for day, record in bars.items():
        db.add(
            a.Bar(
                etf_code=m.CODE,
                trade_date=day,
                is_synthetic=False,
                created_at=datetime.fromisoformat(record["created_at"]),
                **{k: Decimal(record[k]) for k in (*a.RAW, "adj_factor")},
            )
        )
    db.commit()

    def read():
        with db.begin():
            return tuple(
                db.execute(select(t).order_by(t.c.trade_date)).all() for t in (m.BAR, m.HISTORY)
            )

    original = read()
    assert (
        len(original[0]) == 537 and a._joins(original[0], {}) and not a._joins(original[0], factors)
    )
    assert m.run(db, raw, apply=m.DIGEST)["history_delta"] == 535
    assert m.run(db, raw, apply=m.DIGEST)["bar_changes"] == 0
    assert m.run(db, raw, rollback=m.DIGEST)["history_delta"] == -535
    assert read() == original
