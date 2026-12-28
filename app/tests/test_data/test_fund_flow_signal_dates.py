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
        lambda **kw: pd.DataFrame([{"代码": "600001", "上榜日": PREV, "上榜原因": "日涨幅偏离", "龙虎榜净买额": 50_000_000}]),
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
        return pd.DataFrame([{"代码": "600001", "上榜日": DAY, "上榜原因": "日涨幅偏离", "龙虎榜净买额": 50_000_000}])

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


def test_disclosure_windows_and_exchange_quarantine(pipeline, db_session, monkeypatch):
    def row(code, amount, reason):
        return {"代码": code, "上榜日": DAY, "上榜原因": reason, "龙虎榜净买额": amount}

    disclosures = [
        row("920005", 17, "日涨幅偏离"),
        row("920005", 17, "当日换手率"),
        row("920005", 91, "连续三个交易日内累计涨幅偏离"),
        row("600001", 10, "日涨幅偏离"),
        row("600001", 25, "当日换手率"),
        row("600002", 20, "连续三个交易日内累计涨幅偏离"),
        row("600003", 25, None),
        row("900901", 0, "日涨幅偏离"),
    ]
    monkeypatch.setattr(ak, "stock_lhb_detail_em", lambda **kw: pd.DataFrame(disclosures))
    monkeypatch.setattr(ak, "stock_dzjy_mrtj", lambda **kw: pd.DataFrame())
    assert pipeline._run_signals() == 2
    assert any("conflicting daily" in w for w in pipeline.sub_task_warnings)
    db_session.add(FlowSignal(ts_code="920005.SH", trade_date=DAY, composite_score=95))
    db_session.flush()
    result = list_signals(db_session, trade_date=DAY)
    assert result["total"] == 2
    assert {r["ts_code"]: r["lhb_net_buy"] for r in result["items"]} == {
        "920005.BJ": 17, "900901.SH": 0
    }
    assert db_session.query(FlowSignal).count() == 3
    assert all(r["method_version"] == 2 for r in result["items"])


def test_block_trade_requires_directional_evidence(pipeline, db_session, monkeypatch):
    deals = [
        {"证券代码": str(600000+i), "交易日期": DAY, "成交总额": 200, "折溢率": premium}
        for i, premium in enumerate([None, 0, -0.5, 1, float("nan"), float("inf")])
    ]
    monkeypatch.setattr(ak, "stock_lhb_detail_em", lambda **kw: pd.DataFrame())
    monkeypatch.setattr(ak, "stock_dzjy_mrtj", lambda **kw: pd.DataFrame(deals))
    assert pipeline._run_signals() == 2
    assert {r.ts_code: r.block_trade_net for r in db_session.query(FlowSignal)} == {
        "600002.SH": -200, "600003.SH": 200
    }


def test_margin_compares_adjacent_sessions_and_validates_dates(monkeypatch):
    calls = []

    def margin(date):
        calls.append(date)
        return pd.DataFrame([
            {"标的证券代码": "600001", "信用交易日期": int(date),
             "融资余额": 110 if date == "20261228" else 100},
            {"标的证券代码": "600002", "信用交易日期": "20261228", "融资余额": 10},
        ])

    monkeypatch.setattr(ak, "stock_margin_detail_sse", margin)
    provider = FlowSignalsProvider(api_delay=0)
    monday = date(2026, 12, 28)
    assert provider.fetch_margin_change(monday) == [
        {"ts_code": CODE, "trade_date": monday, "margin_net_change": 10}
    ]
    assert provider.fetch_margin_change(date(2026, 12, 27)) == []
    assert calls == ["20261228", "20261225"]


def test_shareholders_require_known_publication_by_target(monkeypatch):
    data = pd.DataFrame([
        {"代码": str(600000+i), "股东户数-增减": 13, "公告日期": notice}
        for i, notice in enumerate([PREV, DAY, date(2026, 12, 28), None, pd.NaT])
    ])
    monkeypatch.setattr(ak, "stock_zh_a_gdhs", lambda **kw: data)
    rows = FlowSignalsProvider(api_delay=0).fetch_shareholder_count(DAY)
    assert [r["notice_date"] for r in rows] == [PREV, DAY]


def test_shareholder_source_date_round_trip_keeps_contributions_numeric(
    pipeline, db_session, monkeypatch
):
    from app.schemas.fund_flow import FlowSignalListResponse

    for fn in ("fetch_lhb_net", "fetch_block_trade"):
        monkeypatch.setattr(pipeline._signals_provider, fn, lambda target: [])
    monkeypatch.setattr(
        pipeline._signals_provider,
        "fetch_shareholder_count",
        lambda target: [
            {
                "ts_code": CODE,
                "shareholder_count_change": 18,
                "trade_date": target,
                "notice_date": PREV,
            }
        ],
    )
    assert pipeline._run_signals() == 1
    payload = FlowSignalListResponse.model_validate(list_signals(db_session, trade_date=DAY))
    row = payload.items[0]
    assert row.method_version == 2
    assert row.shareholder_notice_date == PREV
    assert row.trade_date == DAY
    assert row.score_breakdown and all(isinstance(v, (int, float)) for v in row.score_breakdown.values())
    assert "method_version" not in row.score_breakdown
    assert db_session.query(FlowSignal).one().score_breakdown["shareholder_notice_date"] == PREV.isoformat()


def test_daily_disclosures_reconcile_once_per_code_without_using_legacy_ratio(db_session):
    from app.models.microstructure import LhbRecord
    from scripts.audit_lhb_evidence import audit

    for code, reason, amount in [
        (1, "日振幅", 0), (1, "当日换手", 0), (2, "连续三日累计", 5),
        (3, "日跌", 4), (3, "日振幅", 1), (4, "日振幅", 2), (5, "日振幅", 20),
    ]:
        db_session.add(LhbRecord(ts_code=f"60000{code}.SH", trade_date=DAY, reason=reason,
                                 name="sample", lhb_net_amount=amount, net_buy_amt=amount / 10,
                                 amount=1000))
    for code, value in [(1, 0), (2, 5), (3, 1), (4, 0.2), (6, 7)]:
        db_session.add(FlowSignal(ts_code=f"60000{code}.SH", trade_date=DAY, lhb_net_buy=value,
                                  score_breakdown={"method_version": 2} if code == 1 else None))
    db_session.add(FlowSignal(ts_code="600005.SH", trade_date=PREV, lhb_net_buy=20))
    db_session.flush()
    result = audit(db_session, DAY)
    assert result["disclosures"] == result["row_counts_nonexclusive"]["verified_pct"] == 7
    assert result["unique_daily_amount_codes"] == 3
    assert result["daily_without_signal_amount"] == 1
    assert result["signal_amount_codes"] == 5
    assert result["signal_comparison"] == {
        "v2": {"same_amount": 1},
        "legacy_or_unknown": {
            "no_daily_amount": 1, "conflicting_daily": 1, "different_amount": 1, "no_disclosure": 1,
        },
    }
    assert audit(db_session, PREV)["disclosures"] == 0
    rows = list_signals(db_session, trade_date=DAY)["items"]
    assert {r["ts_code"]: r["lhb_evidence"] for r in rows} == {
        "600001.SH": "same_amount",
        "600002.SH": "no_daily_amount",
        "600003.SH": "conflicting_daily",
        "600004.SH": "different_amount",
        "600006.SH": "no_disclosure",
    }
    previous = list_signals(db_session, ts_code="600005.SH")["items"][0]
    assert previous["trade_date"] == PREV.isoformat()
    assert previous["lhb_evidence"] == "no_disclosure"
    assert previous["lhb_net_buy"] == 20


def test_scope_counts_precede_paging_and_zero_is_measured(db_session):
    db_session.add_all([
        FlowSignal(ts_code=CODE, trade_date=DAY, composite_score=-2, shareholder_count_change=11),
        FlowSignal(ts_code="600002.SH", trade_date=DAY, composite_score=9, block_trade_net=12),
        FlowSignal(ts_code=CODE, trade_date=PREV, composite_score=1, main_net_inflow=3),
    ])
    db_session.commit()
    page = list_signals(db_session, trade_date=DAY, page_size=1, guard_ranking=True)
    assert page["ranking_paused"] and page["items"][0]["ts_code"] == CODE
    assert page["signal_coverage"] == {"main": 0, "margin": 0, "shareholder": 1, "lhb": 0, "block": 1}
    assert list_signals(db_session, trade_date=DAY)["items"][0]["composite_score"] == 9
    db_session.add(FlowSignal(ts_code="600003.SH", trade_date=DAY, main_net_inflow=0))
    db_session.commit()
    page = list_signals(db_session, trade_date=DAY, page_size=1, guard_ranking=True)
    assert not page["ranking_paused"] and page["signal_coverage"]["main"] == 1


def test_rerun_with_broad_outage_preserves_whole_signal(pipeline, db_session, monkeypatch):
    db_session.add(FlowSignal(ts_code=CODE, trade_date=DAY, main_net_inflow=22, composite_score=8))
    db_session.commit()
    monkeypatch.setattr(pipeline._signals_provider, "fetch_lhb_net", lambda target: [])
    monkeypatch.setattr(pipeline._signals_provider, "fetch_block_trade", lambda target: [
        {"ts_code": CODE, "trade_date": target, "block_trade_net": 44}
    ])
    assert pipeline._run_signals() == 0
    row = db_session.query(FlowSignal).one()
    assert row.main_net_inflow == 22 and row.composite_score == 8 and row.block_trade_net is None
    assert any("preserved" in w for w in pipeline.sub_task_warnings)
