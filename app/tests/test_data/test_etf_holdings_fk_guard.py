"""Tests for the etf_holding FK guard in ETFHoldingsPipeline.load().

Regression: the Tushare bulk pull returns the whole market for a period
(including OTC ``.OF`` funds outside the requested whitelist). Rows whose
``etf_code`` is not present in ``etf_info`` violate the
``etf_holding_etf_code_fkey`` FK and used to fail the entire upsert batch.
``load()`` must drop those rows instead.
"""

from datetime import date
from types import SimpleNamespace

import pandas as pd
import pytest

from app.data.pipelines.etf_holdings import ETFHoldingsPipeline
from app.models.etf import ETFInfo


class _FakeInsert:
    """Stand-in for the PostgreSQL ``insert`` statement (SQLite can't
    compile ``ON CONFLICT``), capturing the rows passed to ``values``."""

    def __init__(self, table):
        self.table = table
        self.rows = None
        self.excluded = SimpleNamespace(
            holding_name=None,
            weight=table.c.weight,
            shares=None,
            market_value=None,
            holdings_as_of_date=None,
            source=None,
        )

    def values(self, rows):
        self.rows = rows
        return self

    def on_conflict_do_update(self, **kwargs):
        return self


def _holdings_df(rows):
    base = {
        "holding_code": "600519",
        "holding_name": "贵州茅台",
        "weight": 0.05,
        "shares": 100.0,
        "market_value": 1_000_000.0,
        "snapshot_date": date(2026, 6, 30),
        "source": "tushare",
    }
    return pd.DataFrame([{**base, "etf_code": code} for code in rows])


@pytest.fixture
def pipeline(db_session, monkeypatch):
    db_session.add(ETFInfo(code="510300.SH", name="沪深300ETF"))
    db_session.commit()

    pipe = ETFHoldingsPipeline(db_session)

    captured: list[_FakeInsert] = []

    def fake_pg_insert(table):
        stmt = _FakeInsert(table)
        captured.append(stmt)
        return stmt

    monkeypatch.setattr(
        "app.data.pipelines.etf_holdings.pg_insert",
        fake_pg_insert,
    )
    # Skip executing the (Postgres-only) statement; just record it.
    # Real statements (ORM queries) pass through to the session.
    real_execute = pipe.db.execute

    def fake_execute(stmt, *args, **kwargs):
        if isinstance(stmt, _FakeInsert):
            captured.append(stmt)
            return None
        return real_execute(stmt, *args, **kwargs)

    monkeypatch.setattr(pipe.db, "execute", fake_execute)
    return pipe, captured


def test_load_drops_etf_codes_missing_from_etf_info(pipeline):
    pipe, captured = pipeline
    df = _holdings_df(["510300.SH", "012496.OF"])

    inserted = pipe.load(df)

    assert inserted == 1
    assert len(captured) == 2  # insert stmt + execute call
    rows = captured[0].rows
    assert [r["etf_code"] for r in rows] == ["510300.SH"]


def test_load_returns_zero_when_no_code_matches(pipeline):
    pipe, captured = pipeline
    df = _holdings_df(["012496.OF", "012497.OF"])

    assert pipe.load(df) == 0
    assert captured == []  # no upsert attempted


@pytest.mark.parametrize("bad", [10001, -0.01, 3.6, float("inf"), "bad"])
def test_quarantine_invalid_snapshot_preserves_other_dates(pipeline, bad):
    pipe, captured = pipeline
    df = _holdings_df(["510300.SH"] * 3)
    df["weight"] = [bad, 0.1, 0.05]
    df.loc[1, "holding_code"] = "600519"
    df.loc[2, "snapshot_date"] = date(2026, 3, 31)
    assert pipe.load(df) == 1
    assert pipe._rejected_snapshots == 1
    assert captured[0].rows[0]["snapshot_date"] == date(2026, 3, 31)
    assert pipe.load(_holdings_df(["510300.SH"])) == 1
    assert pipe._rejected_snapshots == 0


def test_only_invalid_basket_never_published(pipeline):
    pipe, captured = pipeline
    df = _holdings_df(["510300.SH"])
    df["weight"] = [12345.6789]
    assert pipe.load(df) == 0
    assert pipe._rejected_snapshots == 1
    assert captured == []


@pytest.mark.parametrize("bad", [None, pd.NaT, "12/01/2025", "2025-02-29", "2999-12-31"])
def test_unknown_period_never_becomes_collection_date(pipeline, bad):
    from app.data.pipelines.etf_holdings import _stamp

    pipe, captured = pipeline
    raw = _holdings_df(["510300.SH"]).drop(columns=["snapshot_date"])
    raw["holdings_as_of_date"] = bad
    assert pipe.load(_stamp(raw, "cninfo")) == 0
    assert pipe._invalid_dates == {"cninfo": 1}
    assert pipe._undated_etfs == 1
    assert captured == []


def test_conflicting_date_holds_only_affected_etf(pipeline, monkeypatch):
    pipe, captured = pipeline
    pipe.db.add(ETFInfo(code="510500.SH", name="中证500ETF"))
    pipe.db.commit()
    df = _holdings_df(["510300.SH", "510300.SH", "510500.SH"])
    df["holdings_as_of_date"] = ["2025-12-31", None, "20260630"]
    df.index = [1, 1, 1]
    monkeypatch.setattr(pipe, "extract", lambda: df)
    result = pipe.run()
    assert result.quality == "partial" and result.records == 1
    assert [r["etf_code"] for r in captured[0].rows] == ["510500.SH"]
    assert pipe._log.extra_data["withheld_etfs_date"] == 1
    assert pipe._log.extra_data["invalid_date_rows"] == {"tushare": 1}


def test_weight_issues_report_source_and_reason_without_raw_data(pipeline, monkeypatch):
    pipe, captured = pipeline
    df = _holdings_df(["510300.SH"] * 3)
    df["weight"] = [-0.1, 1.2, "private-value"]
    df["source"] = ["eastmoney_f10", "tushare", "private-source"]
    monkeypatch.setattr(pipe, "extract", lambda: df)
    result = pipe.run()
    assert result.quality == "failed" and not result.success and captured == []
    metadata = pipe._log.extra_data
    assert metadata["rejected_snapshots"] == 1
    assert metadata["invalid_weight_rows"] == {
        "eastmoney_f10.negative": 1,
        "tushare.above_one": 1,
        "other.non_numeric": 1,
    }
    assert "private" not in str(metadata)


def test_empty_load_is_not_success(pipeline, monkeypatch):
    pipe, _ = pipeline
    monkeypatch.setattr(pipe, "extract", pd.DataFrame)
    result = pipe.run()
    assert not result.success and pipe._log.status == "skipped"
    assert pipe._log.extra_data["reason"] == "no_holdings_rows"
