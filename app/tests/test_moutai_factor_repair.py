"""One-symbol maintenance tool. No production data or API access needed."""

import hashlib
import json
from datetime import date, datetime

import pytest
from sqlalchemy import select, update

from scripts import moutai_factor_repair as m


def _seal(monkeypatch, source, prices):
    raw = (json.dumps(source) + "\n" + json.dumps(prices) + "\n").encode()
    monkeypatch.setattr(m, "DIGEST", hashlib.sha256(raw).hexdigest())
    return raw


@pytest.fixture
def sample(db_session, monkeypatch):
    db = db_session
    db.add(
        m.ETFInfo(
            code=m.CODE, name="贵州茅台", market="A股", instrument_type="STOCK", status="active"
        )
    )
    db.flush()
    days = [m.LEFT, m.START, date(2022, 10, 25), date(2024, 12, 31), m.END, m.RIGHT]
    monkeypatch.setattr(m, "COUNT", len(days) - 2)
    stamp = datetime(2026, 1, 2, 3, 4, 5)
    raw = dict.fromkeys(m.RAW, 100)
    raw["change_pct"] = 0
    records = []
    daily = []
    for day in days:
        factor = 7 if day in (m.LEFT, m.RIGHT) else 1
        db.execute(
            m.BAR.insert().values(
                etf_code=m.CODE,
                trade_date=day,
                created_at=stamp,
                adj_factor=factor,
                is_synthetic=False,
                **raw,
            )
        )
        records.append(
            dict(
                trade_date=day.isoformat(),
                created_at=stamp.isoformat(),
                adj_factor=factor,
                is_synthetic=False,
                history_factor=None,
                history_source=None,
                **raw,
            )
        )
        daily.append(
            dict(
                trade_date=day.strftime("%Y%m%d"),
                ts_code=m.CODE,
                pct_chg=raw["change_pct"],
                **{k: v for k, v in raw.items() if k != "change_pct"},
            )
        )
    db.commit()

    def metadata(api, dates):
        return {
            "http": 200,
            "code": 0,
            "api_name": api,
            "params": {
                "ts_code": m.CODE,
                "start_date": dates[0]["trade_date"],
                "end_date": dates[-1]["trade_date"],
            },
        }

    source = metadata("adj_factor", daily[1:-1]) | {
        "bars": records[1:-1],
        "factors": [[r["trade_date"], 7] for r in daily[1:-1]],
    }
    prices = metadata("daily", daily) | {"guards": [records[0], records[-1]], "daily": daily}
    return _seal(monkeypatch, source, prices)


def _rows(db):
    with db.begin():
        return tuple(
            db.execute(select(t).order_by(t.c.trade_date)).all() for t in (m.BAR, m.HISTORY)
        )


def test_pair_repair_and_inverse_are_idempotent(db_session, sample):
    db = db_session
    before = _rows(db)
    assert m.run(db, sample)["before"] == "original"
    assert _rows(db) == before
    result = m.run(db, sample, apply=m.DIGEST)
    assert (result["bar_changes"], result["history_delta"]) == (4, 4)
    bars, history = _rows(db)
    assert bars[0] == before[0][0] and bars[-1] == before[0][-1]
    assert len(history) == 4
    assert all(
        (h.source, h.trade_date, h.adj_factor) == (m.TAG, b.trade_date, b.adj_factor)
        for b, h in zip(bars[1:-1], history, strict=True)
    )
    assert m.run(db, sample, apply=m.DIGEST)["bar_changes"] == 0
    assert m.run(db, sample)["before"] == "repaired"
    assert _rows(db) == (bars, history)
    assert m.run(db, sample, rollback=m.DIGEST)["history_delta"] == -4
    assert m.run(db, sample, rollback=m.DIGEST)["bar_changes"] == 0
    assert _rows(db) == before


@pytest.mark.parametrize(
    "problem", ["identity", "duplicate", "ohlc", "anchor", "rate", "synthetic", "missing", "date"]
)
def test_bad_evidence_blocks_even_with_approved_digest(problem, db_session, sample, monkeypatch):
    source, prices = map(json.loads, sample.splitlines())
    if problem == "identity":
        source["params"]["ts_code"] = "000001.SZ"
    elif problem == "duplicate":
        prices["daily"][0] = prices["daily"][1]
    elif problem == "ohlc":
        prices["daily"][2]["low"] = 99
    elif problem == "anchor":
        prices["guards"][0]["adj_factor"] = 6
    elif problem == "rate":
        source["factors"][1][1] = 6
    elif problem == "synthetic":
        source["bars"][0]["is_synthetic"] = True
    elif problem == "missing":
        source["factors"].pop()
    elif problem == "date":
        source["factors"][1][0] = "20221026"
    evidence = _seal(monkeypatch, source, prices)
    with pytest.raises(m.Conflict):
        m.run(db_session, evidence, apply=m.DIGEST)


def test_wrong_digest_or_approval(db_session, sample):
    with pytest.raises(m.Conflict, match="approval_digest"):
        m.run(db_session, sample, apply="wrong")
    with pytest.raises(m.Conflict, match="snapshot_digest"):
        m.run(db_session, sample + b" ", apply=m.DIGEST)


@pytest.mark.parametrize(
    "drift", ["price", "version", "factor", "issuer", "foreign_history", "edited_history"]
)
def test_drift_never_replaced_or_deleted(db_session, sample, drift):
    db = db_session
    rollback = drift == "edited_history"
    if rollback:
        m.run(db, sample, apply=m.DIGEST)
    if drift == "foreign_history":
        db.execute(
            m.HISTORY.insert().values(
                etf_code=m.CODE, trade_date=m.START, adj_factor=7, source="other"
            )
        )
    elif rollback:
        db.execute(
            update(m.HISTORY)
            .where(m.HISTORY.c.trade_date == m.START)
            .values(updated_at=datetime(2026, 1, 1))
        )
    elif drift == "issuer":
        db.execute(update(m.ETFInfo).values(instrument_type="ETF"))
    else:
        mismatch = {
            "price": {"high": 101},
            "version": {"created_at": datetime(2020, 1, 1)},
            "factor": {"adj_factor": 2},
        }
        db.execute(update(m.BAR).where(m.BAR.c.trade_date == m.START).values(**mismatch[drift]))
    db.commit()
    current = _rows(db)
    with pytest.raises(m.Conflict):
        m.run(db, sample, **{"rollback" if rollback else "apply": m.DIGEST})
    assert _rows(db) == current


@pytest.mark.parametrize("action", ["apply", "rollback"])
def test_failure_on_postcheck_rolls_back_both_tables(monkeypatch, db_session, sample, action):
    db = db_session
    if action == "rollback":
        m.run(db, sample, apply=m.DIGEST)
    initial = _rows(db)
    write = m._write

    def corrupt(*args):
        write(*args)
        db.execute(update(m.BAR).where(m.BAR.c.trade_date == m.END).values(adj_factor=2))

    monkeypatch.setattr(m, "_write", corrupt)
    with pytest.raises(m.Conflict, match="bar_factor_drift"):
        m.run(db, sample, **{action: m.DIGEST})
    assert _rows(db) == initial
