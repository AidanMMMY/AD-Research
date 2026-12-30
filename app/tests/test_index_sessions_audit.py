from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from scripts.audit_index_sessions import audit, compare, sessions

END = datetime(2026, 12, 30, 15, 36, tzinfo=UTC)
DAYS = [date(2026, 12, day) for day in (24, 25, 28, 29, 30)]


def test_calendars_do_not_count_pending_us_session_or_infer_christmas():
    assert sessions("cn_a", DAYS[0], DAYS[-1], END) == (DAYS[-1], set(DAYS))
    assert sessions("us", DAYS[0], DAYS[-1], END) == (DAYS[3], {DAYS[0], DAYS[2], DAYS[3]})
    with pytest.raises(ValueError, match="coverage"):
        sessions("us", date(2025, 12, 31), date(2026, 1, 2), END)
    with pytest.raises(ValueError, match="aware"):
        sessions("us", DAYS[0], DAYS[-1], END.replace(tzinfo=None))
    with pytest.raises(ValueError):
        sessions("cn_a", DAYS[4], DAYS[3], END)


def test_compare_does_not_splice_or_treat_bad_values_as_absent():
    a, b, c, d, e = DAYS
    out = compare({a, b, c, d}, {a: 1, b: float("nan"), c: 0, d: 3, e: 7}, {a: 1.05, c: -1, d: 3})
    assert out["invalid_bars"] == [b, c]
    assert out["unexpected_bars"] == [e]
    assert out["paired"] == 2
    assert out["invalid_cards"] == [c]
    assert out["missing_interior_cards"] == [b]
    assert out["close_difference_over_001"] == [a]
    assert compare({a, b, c, d}, {}, {b: 2, c: 4})["missing_interior_cards"] == []


def test_index_audit_same_source_calendar_and_region():
    with create_engine("sqlite://").connect() as db:
        db.execute(text("create table global_index_daily_bar (code,trade_date,source,close)"))
        db.execute(text("create table macro_indicator (code,period,source,region,value)"))
        db.execute(
            text(
                "insert into global_index_daily_bar values ('global_ndx','2026-12-24','yfinance',100)"
            )
        )
        db.execute(
            text(
                """insert into macro_indicator values
          ('global_ndx','2026-12-24','fred','global',100),
          ('global_ndx','2026-12-24','yfinance','us',100),
          ('global_ndx','2026-12-25','yfinance','global',101),
          ('global_ndx','2026-12-28','yfinance','global',102),
          ('global_ndx','2026-12-30','yfinance','global',103)"""
            )
        )
        data = audit(db, DAYS[0], DAYS[-1], END)
        nasdaq = data["us"]["series"]["global_ndx"]
        assert nasdaq["missing_cards"] == [DAYS[0], DAYS[3]]
        assert nasdaq["missing_bars"] == DAYS[2:4]
        assert nasdaq["unexpected_cards"] == [DAYS[1]]
        assert nasdaq["paired"] == 0 and nasdaq["valid_cards"] == 1
        assert data["cn_a"]["series"]["global_shcomp"]["missing_bars"] == DAYS


def test_ledger_audit_includes_missing_and_manual_without_private_output():
    sql = (
        Path(__file__).resolve().parents[2] / "scripts/audit_paper_ledger_evidence.sql"
    ).read_text()
    with create_engine("sqlite://").connect() as db:
        for ddl in (
            "paper_trade_order(status,filled_at,account_id,instrument_code,signal_id,order_type,created_at)",
            "paper_trade_account(id,scheduled_since,currency)",
            "etf_info(code,currency)",
            "signal(id,etf_code,signal_type,created_at)",
        ):
            db.execute(text("create table " + ddl))
        db.execute(text("insert into paper_trade_account values (1,null,'USD'),(2,3,'CNY')"))
        db.execute(text("insert into etf_info values ('a','USD'),('b','CNY')"))
        db.execute(text("insert into signal values (9,'a','BUY',2)"))
        db.execute(
            text(
                """insert into paper_trade_order values ('filled',1,1,'a',9,'BUY',1),
           ('filled',3,1,'b',9,'SELL',3),('filled',2,2,'c',null,'BUY',2)"""
            )
        )
        result = db.execute(text(sql)).mappings().one()
        assert result["orders"] == 3 and result["no_linked_signal"] == 1
        assert result["different_direction"] == result["different_instrument"] == 1
        assert (
            result["unknown_currency"]
            == result["same_currency"]
            == result["different_currency"]
            == 1
        )
        assert result["before_current_schedule"] == result["signal_created_later"] == 1
        assert result["no_current_schedule"] == 2 and "account_id" not in result
