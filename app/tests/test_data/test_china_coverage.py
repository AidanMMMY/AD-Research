"""Cross-check economic periods, flow units and idempotent T+1 repair offline."""

from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from app.data.pipelines import fund_flow
from app.data.providers import china_observations as cn
from app.data.providers import dated_fund_flow as flow
from app.models.fund_flow import EtfFundFlow, IndividualFundFlow
from app.models.macro import MacroIndicator
from app.services.digest.collector import DigestDataCollector
from app.services.macro import scheduler
from app.services.macro_service import MacroDataService

DAY = date(2026, 12, 29)
MONDAY = date(2026, 12, 28)
FRIDAY = date(2026, 12, 25)
CODE = "510300.SH"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(cn, "_today", lambda: DAY)
    monkeypatch.setattr(fund_flow, "_shanghai_today", lambda: DAY)
    monkeypatch.setattr(cn._limiter, "acquire", lambda: None)
    monkeypatch.setattr(flow._limiter, "acquire", lambda: None)
    monkeypatch.setattr(flow, "_client", lambda: None)
    monkeypatch.setattr(cn.requests, "get", Mock(side_effect=AssertionError("offline")))


def test_period_end_and_distinct_cpi_series(db_session, monkeypatch):
    row = {
        "REPORT_DATE": "2026-11-01 00:00:00",
        "TIME": "2026年11月份",
        "NATIONAL_SAME": 0.6,
        "NATIONAL_SEQUENTIAL": -0.2,
    }
    response = Mock()
    response.json.return_value = {
        "result": {
            "data": [
                row,
                row,
                {**row, "TIME": "2026年10月份"},
                {**row, "REPORT_DATE": "2026-12-01 00:00:00", "TIME": "2026年12月份"},
            ]
        }
    }
    monkeypatch.setattr(cn.requests, "get", Mock(return_value=response))
    service = MacroDataService(db_session)
    rows = cn.eastmoney("CPI")
    assert {r["code"]: r["value"] for r in rows} == {"cpi_mom": -0.2, "cpi_yoy": 0.6}
    assert len(rows) == 2 and rows[0]["period"] == date(2026, 11, 30)
    service.upsert_observations(
        "cn",
        "akshare",
        [{**rows[0], "period": date(2025, 8, 9), "value": -9, "name_zh": "CPI 月率"}],
    )
    service.upsert_observations("cn", "eastmoney", rows)
    assert service.get_series("cpi_yoy")["points"] == [{"period": date(2026, 11, 30), "value": 0.6}]
    assert service.get_series("cpi_yoy", source="akshare")["points"][0]["value"] == -9
    assert all(not r["prev_value"] for r in service.latest_snapshot("cn")["items"])
    response.json.return_value = {"result": {"data": [row, {**row, "NATIONAL_SAME": 4}]}}
    with pytest.raises(ValueError, match="Conflicting"):
        cn.eastmoney("CPI")


@pytest.mark.parametrize(
    ("table", "field", "period", "label", "want", "value"),
    [
        ("GDP", "SUM_SAME", "2026-09-01", "2026年第1-3季度", "gdp_ytd_yoy", 4.6),
        ("PMI", "MAKE_INDEX", "2026-11-01", "2026年11月份", "pmi_manufacturing", 49.4),
        ("CURRENCY_SUPPLY", "BASIC_CURRENCY_SAME", "2026-11-01", "2026年11月份", "m2_yoy", 7.1),
    ],
)
def test_economic_field_selection(monkeypatch, table, field, period, label, want, value):
    response = Mock()
    response.json.return_value = {
        "result": {
            "data": [
                {
                    "REPORT_DATE": period + " 00:00:00",
                    "TIME": label,
                    field: value,
                    "MAKE_SAME": 10,
                    "BASIC_CURRENCY": 30000,
                    "FIRST_SAME": 0,
                }
            ]
        }
    }
    monkeypatch.setattr(cn.requests, "get", Mock(return_value=response))
    (row,) = cn.eastmoney(table)
    assert (row["code"], row["value"], row["period"].day) == (want, value, 30)


def test_nbs_checks_headline_and_excludes_qoq(monkeypatch):
    def table(rows):
        return (
            "<table>"
            + "".join(
                "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows
            )
            + "</table>"
        )

    header = table(
        [
            ["", "绝对额（亿元）", "比上年同期增长（%）"],
            ["三季度", "前三季度", "三季度", "前三季度"],
            ["GDP", 1, 2, 4.5, 4.6],
            ["注"],
        ]
    )
    series = table(
        [
            ["单位：%"],
            ["年份", "1季度", "2季度", "3季度", "4季度"],
            [2026, 5, 4.3, 4.5, ""],
            ["注：同比增长速度为与上年同期对比的增长速度。"],
        ]
    )
    title = "<title>2026年三季度国内生产总值初步核算结果</title>"
    response = Mock()
    response.content = (
        title + header + series + series.replace("同比", "环比").replace("4.5", "1.2")
    ).encode()
    monkeypatch.setattr(cn.requests, "get", Mock(return_value=response))
    rows = cn.nbs_quarterly_gdp()
    assert [row["value"] for row in rows] == [5, 4.3, 4.5]
    response.content = (title + header + series.replace("4.5", "1.2")).encode()
    with pytest.raises(ValueError, match="headline"):
        cn.nbs_quarterly_gdp()


def test_shibor_dated_tenors_not_basis_points():
    pro = Mock()
    row = {"date": "20261228", **{field: 1.253 for field in cn._TENORS}}
    pro.shibor.return_value = pd.DataFrame(
        [row, {**row, "date": "20261230"}, {**row, "date": "20251031"}]
    )
    rows = cn.shibor(pro=pro)
    assert len(rows) == 8
    assert all(r["period"] == MONDAY and r["value"] == 1.253 and r["unit"] == "%" for r in rows)


def test_scheduler_nbs_only_once_and_digest_skips_stale(db_session, monkeypatch):
    gdp = [
        {
            "code": "gdp_yoy",
            "name_zh": "GDP 单季同比",
            "unit": "%",
            "period": cn.GDP_VINTAGE,
            "value": 4.5,
        }
    ]
    fetch = Mock(return_value=gdp)
    monkeypatch.setattr("app.core.database.SessionLocal", lambda: db_session)
    monkeypatch.setattr(cn, "nbs_quarterly_gdp", fetch)
    monkeypatch.setattr(scheduler, "_provider_methods", lambda provider: [])
    for _ in range(2):
        assert not scheduler.run_china_macro_refresh.__wrapped__()["failed"]
    fetch.assert_called_once()
    assert db_session.query(MacroIndicator).one().source == "nbs"
    MacroDataService(db_session).upsert_observations(
        "cn",
        "akshare",
        [{"code": "cpi_yoy", "period": "2001-05-01", "name_zh": "旧月率", "value": -1.1}],
    )
    ctx = SimpleNamespace(facts={})
    DigestDataCollector(db_session)._collect_macro(ctx)
    assert "旧月率" not in ctx.facts["macro"]


def test_individual_uses_dated_amounts_and_rejects_conflicts(db_session, monkeypatch):
    pro = Mock()
    valid = {
        "ts_code": "000555.SZ",
        "trade_date": "20261229",
        "net_amount": 76890.21,
        "buy_lg_amount": -6849.08,
        "net_amount_rate": 25.27,
    }
    pro.moneyflow_dc.return_value = pd.DataFrame(
        [
            valid,
            {**valid, "ts_code": "000555.SH"},
            {**valid, "trade_date": "20261228"},
            {**valid, "ts_code": "600001.SH"},
            {**valid, "ts_code": "600001.SH", "net_amount": 123},
            {**valid, "ts_code": "600002.SH", "net_amount": float("inf")},
            {**valid, "ts_code": "510010.SH"},
            {**valid, "ts_code": "920002.BJ", "net_amount": 0},
        ]
    )
    monkeypatch.setattr(flow, "_client", lambda: pro)
    job = fund_flow.FundFlowPipeline(db_session, DAY)
    assert job._run_individual() == 2
    assert job._fetch_main_map(DAY) == {"000555.SZ": 768902100, "920002.BJ": 0}
    stock = db_session.query(IndividualFundFlow).filter_by(ts_code="000555.SZ").one()
    assert stock.large_net == -68490800 and float(stock.main_net_pct) == 25.27
    assert stock.source == "tushare_dc" and stock.small_net is None


def test_repair_prior_nulls_without_relabeling_or_overwriting(db_session, monkeypatch):
    pro = Mock()
    seed = {
        "trade_date": "20261228",
        "ts_code": CODE,
        "fd_share": 12,
        "fund_type": "ETF",
        "market": "SH",
    }

    def shares(trade_date):
        if trade_date == "20261229":
            return pd.DataFrame([seed])
        return pd.DataFrame(
            [
                seed,
                {**seed, "market": "SZ", "fd_share": 99},
                {**seed, "fund_type": "LOF", "fd_share": 100},
                {**seed, "ts_code": "510010.SH"},
            ]
        )

    pro.fund_share.side_effect = shares
    monkeypatch.setattr(flow, "_client", lambda: pro)
    job = fund_flow.FundFlowPipeline(db_session, DAY)
    db_session.add_all(
        [
            EtfFundFlow(ts_code=CODE, trade_date=FRIDAY, shares_outstanding=100000),
            EtfFundFlow(ts_code=CODE, trade_date=MONDAY, price=3, net_value=2.9),
            EtfFundFlow(ts_code="510010.SH", trade_date=MONDAY, shares_outstanding=5),
        ]
    )
    db_session.commit()
    monkeypatch.setattr(job._etf_provider, "fetch_etf_spot", lambda: [])
    monkeypatch.setattr(
        job._etf_provider,
        "fetch_etf_fund_daily",
        lambda: [{"trade_date": DAY, "ts_code": CODE, "price": 4}],
    )
    assert job._run_etf() == 1
    previous = db_session.query(EtfFundFlow).filter_by(ts_code=CODE, trade_date=MONDAY).one()
    assert previous.shares_outstanding == 120000 and previous.inferred_net_inflow == 60000
    assert previous.price == 3 and float(previous.net_value) == 2.9
    assert (
        db_session.query(EtfFundFlow).filter_by(ts_code="510010.SH").one().shares_outstanding == 5
    )
    assert db_session.query(EtfFundFlow).filter_by(trade_date=DAY).one().shares_outstanding is None
    assert job.dated_inputs == {"fund_share_previous": 1, "fund_share_current": 0}
    pro.fund_share.return_value = None
    pro.fund_share.side_effect = lambda trade_date: pd.DataFrame(
        [{**seed, "trade_date": trade_date, "fd_share": 13}]
    )
    assert job._run_etf() == 1
    assert (
        db_session.query(EtfFundFlow).filter_by(trade_date=DAY).one().inferred_net_inflow == 40000
    )
    assert pro.fund_share.call_count == 3


def test_previous_nav_only_fills_existing_same_date_and_never_reuses_today_price(
    db_session, monkeypatch
):
    import akshare as ak

    job = fund_flow.FundFlowPipeline(db_session, DAY)
    db_session.add_all(
        [
            EtfFundFlow(ts_code=CODE, trade_date=MONDAY, price=3, shares_outstanding=120),
            EtfFundFlow(
                ts_code="510010.SH", trade_date=MONDAY, price=5, net_value=4, shares_outstanding=120
            ),
        ]
    )
    db_session.commit()
    frame = pd.DataFrame(
        [
            {"基金代码": code, "市价": 7, "2026-12-29-单位净值": None, "2026-12-28-单位净值": 2}
            for code in ("510300", "510010", "510020")
        ]
    )
    monkeypatch.setattr(job._etf_provider, "fetch_etf_spot", lambda: [])
    monkeypatch.setattr(ak, "fund_etf_fund_daily_em", lambda: frame)
    assert job._run_etf() == 3
    rows = db_session.query(EtfFundFlow).filter_by(trade_date=MONDAY).all()
    assert len(rows) == 2
    prior = {r.ts_code: r for r in rows}
    assert prior[CODE].price == 3 and prior[CODE].net_value == 2 and prior[CODE].premium_rate == 50
    assert prior["510010.SH"].net_value == 4 and job.dated_inputs["nav_previous"] == 1
    assert all(r.net_value is None for r in db_session.query(EtfFundFlow).filter_by(trade_date=DAY))


def test_undated_fallback_must_not_acquire_today(db_session, monkeypatch):
    job = fund_flow.FundFlowPipeline(db_session, DAY)
    provider = job._ff_provider
    monkeypatch.setattr(provider, "_fetch_individual_rank_akshare", lambda indicator: [])
    data = [
        {"f12": "600519", "f62": 123},
        {"f12": "000001", "f62": 30, "f297": 20261228},
        {"f12": "600001", "f62": 100, "f297": 20261229},
    ]
    monkeypatch.setattr(provider, "_em_clist", lambda params: data)
    assert job._run_individual() == 1
    assert job._fetch_main_map(DAY) == {"600001.SH": 100}
    assert "excluded 2" in job.sub_task_warnings[0]


def test_zero_amounts_are_not_the_same_as_a_missing_session(db_session):
    from app.models.fund_flow import DC_BUCKETS
    from app.services.fund_flow_service import list_individual

    zero = dict.fromkeys(DC_BUCKETS, 0)
    for code, source, change in [
        ("600001.SH", "tushare_dc", {}),
        ("600002.SH", "tushare_dc", {"small_net": 1, "medium_net": -1}),
        ("600003.SH", "eastmoney", {}),
        ("600004.SH", "tushare_dc", {"medium_net": None}),
    ]:
        db_session.add(IndividualFundFlow(
            ts_code=code, source=source, trade_date=DAY, **(zero | change)
        ))
    db_session.commit()
    result = list_individual(db_session, trade_date=DAY)
    assert {r["ts_code"] for r in result["items"]} == {"600002.SH", "600003.SH", "600004.SH"}
    assert db_session.query(IndividualFundFlow).count() == 4

    pro = Mock()
    record = {"ts_code": "600001.SH", "trade_date": DAY.strftime("%Y%m%d"),
              "net_amount": 0, "net_amount_rate": 0}
    for bucket in ("elg", "lg", "md", "sm"):
        record[f"buy_{bucket}_amount"] = record[f"buy_{bucket}_amount_rate"] = 0
    pro.moneyflow_dc.return_value = pd.DataFrame([
        record, dict(record, ts_code="600002.SH", buy_sm_amount=1, buy_md_amount=-1)
    ])
    assert [r["ts_code"] for r in flow.individual_session(DAY, pro=pro)] == ["600002.SH"]


def test_morning_shares_use_only_existing_rows_and_previous_session(db_session, monkeypatch):
    job = fund_flow.FundFlowPipeline(db_session, DAY)
    db_session.add_all([
        EtfFundFlow(ts_code=CODE, trade_date=FRIDAY, price=2, shares_outstanding=100),
        EtfFundFlow(ts_code=CODE, trade_date=MONDAY, price=3),
        EtfFundFlow(ts_code=CODE, trade_date=DAY, price=10),
    ])
    db_session.commit()
    fetch = Mock(return_value=[
        {"ts_code": CODE, "trade_date": MONDAY, "shares_outstanding": 115},
        {"ts_code": CODE, "trade_date": DAY, "shares_outstanding": 200},
    ])
    monkeypatch.setattr(job, "_dated_shares", fetch)
    result = job.complete_previous_shares()
    assert result["written"] == 1
    assert job.complete_previous_shares()["skipped"]
    fetch.assert_called_once_with(MONDAY)
    assert db_session.query(EtfFundFlow).filter_by(trade_date=MONDAY).one().inferred_net_inflow == 45
    assert db_session.query(EtfFundFlow).filter_by(trade_date=DAY).one().shares_outstanding is None
