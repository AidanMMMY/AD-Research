"""The ETF response, its ordering and coverage must use the same evidence."""

from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.v1 import fund_flow
from app.models.etf import ETFCorporateAction, ETFInfo
from app.models.fund_flow import EtfFundFlow
from app.services.fund_flow_service import list_etf

FRI = date(2026, 12, 25)
MON = date(2026, 12, 28)
TUE = date(2026, 12, 29)


def quote(code, day, shares, delta=None, estimate=None, price=2):
    return EtfFundFlow(
        ts_code=code,
        trade_date=day,
        shares_outstanding=shares,
        price=price,
        net_value=1.99,
        premium_rate=0.5,
        shares_change=delta,
        inferred_net_inflow=estimate,
    )


def test_legacy_multi_session_estimate_is_withheld_through_http():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    for model in (ETFInfo, ETFCorporateAction, EtfFundFlow):
        model.__table__.create(engine)
    app = FastAPI()
    app.include_router(fund_flow.router, prefix="/api/v1")
    app.dependency_overrides[fund_flow.get_current_user] = lambda: object()
    with Session(engine) as db, TestClient(app) as client:
        app.dependency_overrides[fund_flow.get_db] = lambda: db
        bad = quote("510300.SH", date(2026, 11, 17), 200, 100, 200)
        db.add_all(
            [
                quote("510300.SH", date(2026, 11, 11), 100),
                quote("510300.SH", date(2026, 11, 16), None),
                bad,
            ]
        )
        db.flush()
        response = client.get("/api/v1/fund-flow/etf?trade_date=2026-11-17")
        assert response.status_code == 200
        body = response.json()
        assert body["coverage"] == {
            "shares": 1,
            "premiums": 1,
            "estimates": 0,
            "withheld_estimates": 1,
        }
        row = body["items"][0]
        assert row["shares_change"] is row["inferred_net_inflow"] is None
        assert (row["shares_outstanding"], row["price"], row["net_value"]) == (200, 2, 1.99)
        assert (bad.shares_change, bad.inferred_net_inflow) == (100, 200)
        assert not db.dirty
    engine.dispose()


@pytest.mark.parametrize("order", ["inferred_net_inflow", "shares_change"])
@pytest.mark.parametrize("descending", [True, False])
def test_mask_before_sort_and_page_keeps_zero_and_full_counts(db_session, order, descending):
    db_session.add_all(
        [
            quote("OLD", date(2026, 12, 24), 1),
            quote("OLD", MON, 501, 500, 1000),
            quote("NEG", FRI, 10),
            quote("NEG", MON, 9, -1, -2),
            quote("ZERO", FRI, 10),
            quote("ZERO", MON, 10, 0, 0),
            quote("POS", FRI, 10),
            quote("POS", MON, 11, 1, 2),
            quote("POS", TUE, 15, 4, 8),
        ]
    )
    db_session.flush()
    sort = ("-" if descending else "") + order
    codes = []
    for page in range(1, 6):
        response = list_etf(db_session, page=page, page_size=1, trade_date=MON, sort=sort)
        assert response["total"] == 4
        assert response["coverage"]["estimates"] == 3
        assert response["coverage"]["withheld_estimates"] == 1
        codes.extend(row["ts_code"] for row in response["items"])
    assert codes == (["POS", "ZERO", "NEG", "OLD"] if descending else ["NEG", "ZERO", "POS", "OLD"])
    latest = list_etf(db_session)
    assert latest["items"][0]["inferred_net_inflow"] == 8
    assert latest["coverage"]["estimates"] == 1


def test_missing_price_mismatch_and_later_registered_actions(db_session):
    for code in ("SPLIT", "REVERSE", "DIV", "BAD", "NOPRICE", "PRICE", "MISSING"):
        db_session.add(quote(code, FRI, 100))
    db_session.add_all(
        [
            quote("SPLIT", MON, 200, 100, 200),
            quote("REVERSE", MON, 50, -50, -100),
            quote("DIV", MON, 200, 100, 200),
            quote("BAD", MON, 150, 120, 240),
            quote("NOPRICE", MON, 150, 50, 100, price=None),
            quote("PRICE", MON, 150, 50, 103),
            quote("MISSING", MON, 150),
        ]
    )
    for code, kind in [("SPLIT", "split"), ("REVERSE", "reverse_split"), ("DIV", "dividend")]:
        db_session.add(
            ETFCorporateAction(
                etf_code=code,
                action_date=date(2026, 12, 26),
                action_type=kind,
                ratio=2,
            )
        )
    db_session.flush()
    result = list_etf(db_session, trade_date=MON)
    rows = {row["ts_code"]: row for row in result["items"]}
    assert result["coverage"]["estimates"] == 1
    assert rows["DIV"]["inferred_net_inflow"] == 200
    for code in ("SPLIT", "REVERSE", "BAD", "MISSING"):
        assert rows[code]["shares_change"] is rows[code]["inferred_net_inflow"] is None
    for code in ("PRICE", "NOPRICE"):
        assert rows[code]["shares_change"] == 50
        assert rows[code]["inferred_net_inflow"] is None


def test_history_calendar_gaps_and_statement_bound(db_session):
    db_session.add_all(
        [
            quote("A", FRI, 100),
            quote("A", date(2026, 12, 26), 120, 20, 40),
            quote("A", MON, 110, 10, 20),
            quote("A", TUE, 90, -20, -40),
            quote("A", date(2028, 1, 4), 150, 60, 120),
            quote("B", MON, 500),
        ]
    )
    db_session.flush()
    calls = []

    @event.listens_for(db_session.get_bind(), "before_cursor_execute")
    def record(_conn, _cursor, statement, *_rest):
        calls.append(statement)

    response = list_etf(db_session, ts_code="A")
    assert response["total"] == 5
    assert [r["inferred_net_inflow"] for r in response["items"]] == [20, -40, None, None, None]
    assert len(calls) == 3  # Calendar dates, checked page with summary, page names.
    calls.clear()
    assert list_etf(db_session, trade_date=MON)["coverage"]["estimates"] == 1
    assert len(calls) == 2
    assert list_etf(db_session, ts_code="UNKNOWN")["items"] == []
