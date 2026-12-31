"""Offline read-only audit and masked replay controls."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from scripts.audit_etf_pairing import (
    CODE,
    EX_DATE,
    PAIR,
    REGISTER,
    SEAMS,
    audit,
    cohort,
    guard,
    preview,
    seams,
    summarize,
)

DAY = date(2026, 12, 28)
PRIOR = date(2026, 12, 25)


def row(**changes):
    fields = {
        "code": CODE,
        "kind": "ETF",
        "day": DAY,
        "price": Decimal("1.2"),
        "close": Decimal("1.2"),
        "shares": None,
        "base": 100,
        "prior_row": CODE,
        "prior_date": PRIOR,
        "bar_shares": None,
        "delta": None,
        "estimate": None,
        "nav": Decimal("1.1"),
        "factor": 1,
        "prior_factor": 1,
        "actions": 0,
    }
    return {**fields, **changes}


def snapshot(n=125, code=CODE, day=DAY):
    return {"ts_code": code, "trade_date": day, "shares_outstanding": n}


def test_staging_requires_exact_observation_and_independent_clearance():
    original = row()
    external = [snapshot(), snapshot(), snapshot(15, day=PRIOR)]
    assert preview(original, external) == ("needs_action_coverage", None)
    assert preview(original, external, action_clear=True) == ("isolated_only", (125, 25, 30))
    assert preview(original, [snapshot(100)], action_clear=True)[1] == (100, 0, 0)
    assert preview(original, [snapshot(90)], action_clear=True)[1] == (90, -10, -12)
    assert original == row()
    with pytest.raises(ValueError):
        summarize([original, original], DAY, PRIOR)


@pytest.mark.parametrize(
    "updates, observations, reason",
    [
        ({"shares": 125}, [snapshot()], "occupied"),
        ({"estimate": 0}, [snapshot()], "occupied"),
        ({}, [snapshot(day=PRIOR), snapshot(code="512000.SZ")], "no_exact_source"),
        ({}, [snapshot(), snapshot(126)], "invalid_or_conflicting"),
        ({}, [snapshot(-1)], "invalid_or_conflicting"),
        ({}, [snapshot(True)], "invalid_or_conflicting"),
        ({}, [snapshot(Decimal("NaN"))], "invalid_or_conflicting"),
        ({"kind": "STOCK"}, [snapshot()], "identity"),
        ({"bar_shares": 110}, [snapshot()], "bar_conflict"),
        ({"prior_row": None}, [snapshot()], "no_base"),
        ({"prior_date": date(2026, 12, 24)}, [snapshot()], "stale_base"),
        ({"base": None}, [snapshot()], "no_base"),
        ({"factor": None}, [snapshot()], "factor_unknown"),
        ({"factor": Decimal("1.01247044")}, [snapshot()], "factor_changed"),
        ({"price": 1}, [snapshot()], "price_unverified"),
        ({"actions": 1}, [snapshot()], "action_window"),
    ],
)
def test_held_rows(updates, observations, reason):
    assert preview(row(**updates), observations, action_clear=True) == (reason, None)


def test_split_requires_separate_registration_and_ex_dates():
    for day in (REGISTER, EX_DATE):
        assert guard(row(day=day)) == "action_window"
    assert guard(row(day=EX_DATE, code="510300.SH")) != "action_window"
    observed = [
        {
            "trade_date": REGISTER,
            "adj_factor": Decimal("1.98951049"),
            "close": Decimal("1.138"),
            "history": None,
            "source": None,
            "is_synthetic": False,
        },
        {
            "trade_date": EX_DATE,
            "adj_factor": 1,
            "close": Decimal("0.572"),
            "history": None,
            "source": None,
            "is_synthetic": False,
        },
    ]
    assert seams(observed)["split_check"] == "split_only_inconsistent"
    assert seams(observed[:1])["split_check"] == "missing_observations"
    observed[0]["adj_factor"] = Decimal("3.1")
    observed[1]["adj_factor"] = Decimal("6.2")
    assert seams(observed)["split_check"] == "split_only_consistent"
    observed[0]["is_synthetic"] = True
    assert seams(observed)["split_check"] == "missing_observations"
    with pytest.raises(ValueError):
        seams(observed * 2)


def test_accounting_replay_is_not_adjustment_or_permission():
    rows = [
        row(shares=100, delta=0, estimate=0),
        row(code="510300.SH", prior_row="510300.SH", shares=105, delta=5, estimate=5),
        row(code="510310.SH", base=None, shares=105, delta=5, estimate=6),
        row(code="510500.SH", base=None, prior_row=None),
    ]
    result = summarize(rows, DAY, PRIOR)
    assert result["masked_replay"] == {"reproduced": 1, "different": 1, "unsupported": 1}
    assert result["missing"] == 1
    assert result["cohorts"]["missing_no_prior_row"] == 1
    assert summarize([], DAY, PRIOR)["rows"] == 0
    for start, end in ((DAY, PRIOR), (date(2026, 12, 14), DAY)):
        with pytest.raises(ValueError):
            audit(None, start, end)


def test_sql_never_skips_to_older_base_and_preserves_missing_history():
    with Session(create_engine("sqlite:///:memory:")) as db:
        for stmt in (
            "CREATE TABLE etf_info(code,instrument_type)",
            "CREATE TABLE etf_corporate_action(etf_code,action_date,action_type)",
            "CREATE TABLE etf_fund_flow(ts_code,trade_date,price,shares_outstanding,"
            "shares_change,inferred_net_inflow,net_value)",
            "CREATE TABLE instrument_daily_bar(etf_code,trade_date,close,shares_outstanding,"
            "adj_factor,is_synthetic)",
            "CREATE TABLE adj_factor_history(etf_code,trade_date,adj_factor,source)",
            "INSERT INTO etf_info VALUES ('512000.SH','ETF')",
            "INSERT INTO etf_fund_flow VALUES ('512000.SH','2026-12-24',1,10,NULL,NULL,1),"
            "('512000.SH','2026-12-28',1,NULL,NULL,NULL,1)",
            "INSERT INTO instrument_daily_bar VALUES ('512000.SH','2026-12-28',1,120,2,1)",
            "INSERT INTO etf_corporate_action VALUES ('512000.SH','2026-12-26','reverse_split')",
        ):
            db.execute(text(stmt))
        pair = db.execute(text(PAIR), {"day": DAY, "prior": PRIOR}).mappings().one()
        assert pair["bar_shares"] is None
        assert cohort(pair) == "missing_no_prior_row"
        assert guard(pair) == "action_window"
        bars = db.execute(text(SEAMS), {"code": CODE, "start": PRIOR, "end": DAY}).mappings().all()
        assert seams(bars)["segments"][0]["history_agrees"] == 0
