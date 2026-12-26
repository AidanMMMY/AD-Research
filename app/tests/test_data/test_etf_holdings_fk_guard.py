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


@pytest.mark.parametrize(
    ("mutation", "reason"),
    [("overlap", "unclear_source"), ("alias", "duplicate_code"), ("large", "over_ten")],
)
def test_conflicting_rosters_are_not_resolved_by_largest_weight(pipeline, monkeypatch, mutation, reason):
    pipe, captured = pipeline
    count = 11 if mutation == "large" else 2
    df = _holdings_df(["510300.SH"] * count)
    df.loc[1, "weight"] = 0.2
    if mutation == "overlap":
        df.loc[1, "source"] = "eastmoney_f10"
    elif mutation == "alias":
        df.loc[1, "holding_code"] = "600519.SH"
    else:
        df["holding_code"] = [str(600001 + i) for i in range(count)]
    monkeypatch.setattr(pipe, "extract", lambda: df)
    result = pipe.run()
    assert result.quality == "failed" and captured == []
    assert pipe._log.extra_data["basket_conflicts"] == {reason: 1}
    assert pipe._log.extra_data["reason"] == "basket_conflict"


@pytest.mark.parametrize(
    ("provider", "code", "reason"),
    [("eastmoney_f10", "600519", "existing_origin"), ("tushare", "600888", "existing_members")],
)
def test_existing_period_is_never_spliced_with_replacement_basket(pipeline, provider, code, reason):
    from app.models.etf import ETFHolding

    pipe, captured = pipeline
    day = date(2026, 6, 30)
    pipe.db.add(ETFHolding(
        etf_code="510300.SH", holding_code=code, weight=.02, source=provider,
        snapshot_date=day, holdings_as_of_date=day,
    ))
    pipe.db.commit()
    df = _holdings_df(["510300.SH"] * 2)
    df.loc[1, "snapshot_date"] = date(2026, 3, 31)
    assert pipe.load(df) == 1
    assert pipe._basket_conflicts == {reason: 1}
    assert captured[0].rows[0]["snapshot_date"] == date(2026, 3, 31)
    assert float(pipe.db.query(ETFHolding).one().weight) == .02


def test_exact_repeats_are_idempotent(pipeline):
    pipe, captured = pipeline
    df = _holdings_df(["510300.SH"] * 2)
    assert pipe.load(df) == 1
    assert pipe._basket_conflicts == {}
    assert len(captured[0].rows) == 1


@pytest.mark.parametrize("reason", ["empty", "duplicate_code", "excess_weight", "missing_code"])
def test_deterministic_holds_do_not_retry_the_market(pipeline, monkeypatch, reason):
    pipe, captured = pipeline
    frame = _holdings_df(["510300.SH", "510300.SH"])
    frame["weight"] = [0.7, 0.4]
    if reason == "excess_weight":
        frame.loc[1, "holding_code"] = "600888"
    if reason == "missing_code":
        frame.loc[1, "holding_code"] = None
    calls = []

    def extract():
        calls.append(1)
        return pd.DataFrame() if reason == "empty" else frame

    monkeypatch.setattr(pipe, "extract", extract)
    monkeypatch.setattr("app.data.pipelines.base.time.sleep", lambda _: pytest.fail("retry"))
    result = pipe.run_with_retry(max_attempts=2)
    assert calls == [1] and not captured and result.defer_retry
    if reason != "empty":
        assert pipe._basket_conflicts == {reason: 1}


def test_retained_weight_counts_towards_final_total(pipeline):
    from app.models.etf import ETFHolding

    pipe, captured = pipeline
    day = date(2026, 6, 30)
    pipe.db.add(ETFHolding(
        etf_code="510300.SH", holding_code="600519", weight=.8, source="tushare",
        snapshot_date=day, holdings_as_of_date=day,
    ))
    pipe.db.commit()
    frame = _holdings_df(["510300.SH", "510300.SH"])
    frame.loc[1, "holding_code"] = "600777"
    frame["weight"] = [None, .3]
    assert pipe.load(frame) == 0
    assert not captured and pipe._basket_conflicts == {"excess_weight": 1}
