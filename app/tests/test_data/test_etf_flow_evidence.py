"""A fund quote must have dated evidence before it affects a cross-day statistic."""
from datetime import date

import akshare as ak
import pandas as pd
import pytest

from app.data.pipelines import fund_flow
from app.data.providers.etf_flow_provider import EtfFlowProvider
from app.models.fund_flow import EtfFundFlow
from app.schemas.fund_flow import EtfFundFlowListResponse
from app.services.fund_flow_service import list_etf

FRI = date(2026, 12, 25)
MON = date(2026, 12, 28)
CODE = "510300.SH"


@pytest.mark.parametrize("reverse", [False, True])
def test_nav_uses_latest_header_and_never_older_cell(monkeypatch, reverse):
    frame = pd.DataFrame([
        {"基金代码": "510300", "2026-12-25-单位净值": 2, "2026-12-24-单位净值": 9,
         "市价": 2.1, "折价率": -50},
        {"基金代码": "159915", "2026-12-25-单位净值": None, "2026-12-24-单位净值": 9,
         "市价": 2.1, "折价率": -40},
    ])
    monkeypatch.setattr(ak, "fund_etf_fund_daily_em", lambda: frame.iloc[:, ::-1] if reverse else frame)
    current, missing = EtfFlowProvider().fetch_etf_fund_daily()
    assert current["trade_date"] == FRI
    assert current["net_value"] == 2
    assert current["premium_rate"] == pytest.approx(5)
    assert missing["net_value"] is missing["premium_rate"] is None


def test_spot_rejects_undated_and_never_stamps_today(monkeypatch):
    frame = pd.DataFrame([
        {"代码": "510300", "数据日期": "20261225", "最新价": 2.1, "最新份额": 120},
        {"代码": "159915", "最新价": 2.1, "最新份额": 140},
    ])
    monkeypatch.setattr(ak, "fund_etf_spot_em", lambda: frame)
    rows = EtfFlowProvider().fetch_etf_spot()
    assert [(r["ts_code"], r["trade_date"]) for r in rows] == [(CODE, FRI)]


def test_adjacent_sessions_sparse_rerun_and_scope(db_session, monkeypatch):
    monkeypatch.setattr(fund_flow, "_shanghai_today", lambda: MON)
    job = fund_flow.FundFlowPipeline(db_session, MON)
    db_session.add_all([
        EtfFundFlow(ts_code=CODE, trade_date=FRI, shares_outstanding=100),
        EtfFundFlow(ts_code="159915.SZ", trade_date=date(2026, 11, 17), shares_outstanding=10),
    ])
    db_session.flush()
    spot = [{"ts_code": c, "trade_date": MON, "shares_outstanding": 120, "price": 2, "net_value": 2}
            for c in (CODE, "159915.SZ")]
    monkeypatch.setattr(job._etf_provider, "fetch_etf_spot", lambda: spot)
    monkeypatch.setattr(job._etf_provider, "fetch_etf_fund_daily", lambda: [])
    assert job._run_etf() == 2
    assert job.etf_coverage == {"rows": 2, "shares": 2, "estimates": 1}
    job._upsert_etf([{"ts_code": CODE, "trade_date": MON, "price": 2.2}])
    payload = EtfFundFlowListResponse.model_validate(list_etf(db_session, trade_date=MON, page_size=1))
    assert payload.total == 2 and payload.coverage == {"shares": 2, "estimates": 1, "premiums": 2}
    row = payload.items[0]
    assert row.ts_code == CODE and row.shares_outstanding == 120
    assert row.inferred_net_inflow == 44 and row.premium_rate == 10
    other = list_etf(db_session, ts_code="159915.SZ", trade_date=MON)
    assert other["coverage"]["estimates"] == 0
    assert other["items"][0]["shares_change"] is None


@pytest.mark.parametrize("kind,expected", [("split", None), ("reverse_split", None), ("dividend", 200)])
def test_t1_retains_units_but_does_not_price_split_as_subscriptions(db_session, monkeypatch, kind, expected):
    from app.models.etf import ETFCorporateAction, ETFInfo

    tue = date(2026, 12, 29)
    monkeypatch.setattr(fund_flow, "_shanghai_today", lambda: tue)
    job = fund_flow.FundFlowPipeline(db_session, tue)
    db_session.add(ETFInfo(code=CODE, name="Example", market="A股", exchange="SSE"))
    db_session.flush()
    db_session.add_all([
        EtfFundFlow(ts_code=CODE, trade_date=FRI, shares_outstanding=100),
        EtfFundFlow(ts_code=CODE, trade_date=MON, price=2),
        ETFCorporateAction(etf_code=CODE, action_date=MON, action_type=kind, ratio=2),
    ])
    db_session.commit()
    monkeypatch.setattr(job, "_dated_shares", lambda day: [
        {"ts_code": CODE, "trade_date": day, "shares_outstanding": 200},
    ])
    assert job.complete_previous_shares()["written"] == 1
    row = db_session.query(EtfFundFlow).filter_by(trade_date=MON).one()
    assert row.shares_outstanding == 200
    assert row.inferred_net_inflow == expected
    assert (row.shares_change is None) == (expected is None)
    assert job._fetch_prev_shares_map(tue)[CODE] == 200
    assert job.complete_previous_shares()["skipped"]
