"""Offline tests for the read-only share/flow evidence checks."""

from datetime import date

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from scripts.audit_fund_gaps import GAPS, LEGACY, flow_rows, session_pairs


@pytest.fixture
def ledger():
    with Session(create_engine("sqlite:///:memory:")) as db:
        for statement in (
            "CREATE TABLE etf_fund_flow(ts_code, trade_date, shares_outstanding, price, "
            "net_value, shares_change, inferred_net_inflow)",
            "CREATE TABLE etf_corporate_action(etf_code,action_date,action_type)",
            "CREATE TABLE instrument_daily_bar(etf_code,trade_date,adj_factor,"
            "shares_outstanding,is_synthetic)",
            "CREATE TABLE adj_factor_history(etf_code,trade_date)",
        ):
            db.execute(text(statement))
        yield db


def test_window_uses_exchange_calendar_and_bounds():
    day = date(2026, 12, 28)
    assert session_pairs(day, day) == [(day, date(2026, 12, 25))]
    assert not session_pairs(date(2026, 12, 26), date(2026, 12, 27))
    with pytest.raises(ValueError):
        session_pairs(date(2026, 11, 1), date(2026, 12, 30))
    with pytest.raises(ValueError):
        session_pairs(day, date(2026, 12, 24))


def test_exact_prior_day_zero_and_unit_change(ledger):
    ledger.execute(
        text("""
      INSERT INTO etf_fund_flow VALUES
        ('A','2026-12-25',10,2,2,NULL,NULL), ('A','2026-12-28',10,2,2,0,0),
        ('B','2026-12-24',10,2,2,NULL,NULL), ('B','2026-12-28',20,2,2,10,20),
        ('C','2026-12-25',10,2,2,NULL,NULL), ('C','2026-12-28',20,1,1,10,10),
        ('D','2026-12-25',NULL,2,2,NULL,NULL), ('D','2026-12-28',20,2,2,NULL,NULL),
        ('E','2026-12-25',10,2,2,NULL,NULL), ('E','2026-12-28',12,2,2,2,40)
    """)
    )
    ledger.execute(
        text("""
      INSERT INTO etf_corporate_action VALUES
        ('A','2026-12-28','dividend'), ('A','2026-12-25','reverse_split'),
        ('C','2026-12-26','split')
    """)
    )
    monday, tuesday = flow_rows(ledger, session_pairs(date(2026, 12, 28), date(2026, 12, 29)))
    assert monday["comparable"] == 2
    assert monday["registered_unit_changes"] == 1
    assert monday["no_previous_row"] == monday["no_base"] == 1
    assert monday["unsupported_estimates"] == 2
    assert monday["mismatches"] == 1
    assert tuesday["stored"] == tuesday["missing_shares"] == 0
    (legacy,) = flow_rows(ledger, session_pairs(date(2026, 12, 28), date(2026, 12, 28)), LEGACY)
    assert legacy["older_base"] == "2026-12-24"
    assert legacy["matches_older_base"] == legacy["nonzero"] == 1


def test_factor_change_is_a_clue_not_a_registered_action(ledger):
    ledger.execute(
        text("""
      INSERT INTO etf_fund_flow VALUES
        ('A.SH','2026-12-28',NULL,2,2,NULL,NULL), ('B.SH','2026-12-28',NULL,2,2,NULL,NULL)
    """)
    )
    ledger.execute(
        text("""
      INSERT INTO instrument_daily_bar VALUES
        ('A.SH','2026-12-25',1,NULL,0), ('A.SH','2026-12-28',2,NULL,0),
        ('B.SH','2026-12-28',1,2000,1)
    """)
    )
    day = date(2026, 12, 28)
    pairs = session_pairs(day, day)
    (group,) = flow_rows(ledger, pairs, GAPS)
    assert group["missing"] == 2
    assert group["same_day_bars"] == group["factor_changes"] == 1
    assert group["bar_shares"] == group["factor_history"] == 0
    assert flow_rows(ledger, pairs)[0]["registered_unit_changes"] == 0
