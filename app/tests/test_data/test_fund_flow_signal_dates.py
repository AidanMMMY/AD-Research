"""Daily flow rankings must never carry event amounts across trading dates."""

from datetime import date

import akshare as ak
import pandas as pd
import pytest

from app.data.pipelines import fund_flow
from app.data.providers.flow_signals_provider import FlowSignalsProvider
from app.models.fund_flow import FlowSignal, IndividualFundFlow
from app.services.fund_flow_service import list_signals

DAY = date(2026, 12, 25)
PREV = date(2026, 12, 24)
CODE = "600001.SH"


@pytest.fixture
def pipeline(db_session, monkeypatch):
    monkeypatch.setattr(fund_flow, "_shanghai_today", lambda: DAY)
    job = fund_flow.FundFlowPipeline(db_session, DAY)
    job._signals_provider = FlowSignalsProvider(api_delay=0)
    for method in ("fetch_margin_change", "fetch_shareholder_count", "fetch_ah_premium"):
        monkeypatch.setattr(job._signals_provider, method, lambda target: [])
    return job


def test_previous_day_events_cannot_create_a_new_ranking(pipeline, db_session, monkeypatch):
    # Reproduce the +30 false positive even if the upstream ignores the date filter.
    monkeypatch.setattr(
        ak,
        "stock_lhb_detail_em",
        lambda **kw: pd.DataFrame([{"代码": "600001", "上榜日": PREV, "龙虎榜净买额": 50_000_000}]),
    )
    monkeypatch.setattr(
        ak,
        "stock_dzjy_mrtj",
        lambda **kw: pd.DataFrame(
            [{"证券代码": "600001", "交易日期": PREV, "成交总额": 50_000_000}]
        ),
    )
    pipeline._run_signals()
    assert list_signals(db_session, trade_date=DAY)["items"] == []
    assert len(pipeline.sub_task_warnings) == 2


def test_mixed_dates_only_count_today_and_preserve_other_signals(pipeline, db_session, monkeypatch):
    db_session.add(IndividualFundFlow(ts_code=CODE, trade_date=DAY, main_net_inflow=25_000_000))
    db_session.commit()
    monkeypatch.setattr(
        pipeline._signals_provider,
        "fetch_lhb_net",
        lambda target: [
            {"ts_code": CODE, "trade_date": PREV, "lhb_net_buy": 50_000_000},
            {"ts_code": CODE, "trade_date": "20261225", "lhb_net_buy": 10_000_000},
            {"ts_code": CODE, "trade_date": None, "lhb_net_buy": 50_000_000},
        ],
    )
    monkeypatch.setattr(
        pipeline._signals_provider,
        "fetch_block_trade",
        lambda target: [
            {"ts_code": CODE, "trade_date": "2026-12-28", "block_trade_net": 50_000_000},
            {"ts_code": CODE, "trade_date": DAY, "block_trade_net": -25_000_000},
            {"ts_code": "600002.SH", "block_trade_net": 50_000_000},
        ],
    )
    assert pipeline._run_signals() == 1
    row = db_session.query(FlowSignal).one()
    assert (row.ts_code, row.trade_date) == (CODE, DAY)
    assert (row.lhb_net_buy, row.block_trade_net) == (10_000_000, -25_000_000)
    assert row.composite_score == 9  # main +10, LHB +4, block -5
    assert row.score_breakdown["coverage"] == 0.7
    assert list_signals(db_session, trade_date=DAY)["items"][0]["composite_score"] == 9


def test_provider_requests_only_the_target_session(pipeline, db_session, monkeypatch):
    # Both feeds accept an inclusive point range. Earlier days are not part of this job.
    requests = []

    def lhb(start_date, end_date):
        requests.append((start_date, end_date))
        return pd.DataFrame([{"代码": "600001", "上榜日": DAY, "龙虎榜净买额": 50_000_000}])

    def block(start_date, end_date):
        requests.append((start_date, end_date))
        return pd.DataFrame(
            [{"证券代码": "600001", "交易日期": DAY, "成交总额": 50_000_000, "折溢率": 1}]
        )

    monkeypatch.setattr(ak, "stock_lhb_detail_em", lhb)
    monkeypatch.setattr(ak, "stock_dzjy_mrtj", block)
    assert pipeline._run_signals() == 1
    assert db_session.query(FlowSignal).one().composite_score == 30
    assert requests == [("20261225", "20261225")] * 2
    assert not pipeline.sub_task_warnings
