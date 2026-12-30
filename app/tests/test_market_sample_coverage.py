"""Regression tests for measured exchange samples and the independent market total."""

from datetime import date, timedelta
from types import SimpleNamespace

from app.api.v1.fund_flow import list_market_fund_flow
from app.data.pipelines.market_fund_flow import MarketFundFlowPipeline
from app.models.fund_flow import IndividualFundFlow, MarketFundFlow
from app.schemas.fund_flow import MarketFundFlowOut
from app.services.digest.collector import DigestDataCollector
from app.services.fund_flow_service import list_market

DAY = date(2026, 12, 24)


def individual(code, amount, day=DAY):
    return IndividualFundFlow(ts_code=code, trade_date=day, main_net_inflow=amount)


def test_market_and_digest_use_the_same_dated_non_null_samples(db_session, monkeypatch):
    db_session.add_all(
        [
            individual("600001.SH", None),
            individual("000001.SZ", 40),
            individual("000002.SZ", -40),
            individual("000003.SZ", None),
            individual("600001.SH", 99, DAY - timedelta(days=1)),
            individual("920001.BJ", 100),
            MarketFundFlow(market="SZ", trade_date=DAY, source="derived", main_net_inflow=40),
            MarketFundFlow(
                market="ALL", trade_date=DAY, source="akshare", main_net_inflow=900000000
            ),
        ]
    )
    db_session.commit()
    report = MarketFundFlowOut.model_validate(list_market_fund_flow(None, 30, db_session))
    assert report.trade_date == DAY
    assert report.sh_sample_count == 0 and report.sh_main_net_inflow is None
    assert report.sz_sample_count == 2 and report.sz_main_net_inflow == 0
    assert report.total_main_net_inflow == 900000000 and report.total_main_net_pct is None
    # No refresh of stale derived snapshots on a read.
    assert db_session.query(MarketFundFlow).filter_by(market="SZ").one().main_net_inflow == 40
    job = MarketFundFlowPipeline(db_session, target_date=DAY)
    assert job._aggregate_individual(DAY, ".SH") is None
    sums = job._aggregate_individual(DAY, ".SZ")
    assert sums["main_net_inflow"] == 0 and sums["large_net"] is None
    monkeypatch.setattr(
        "app.services.digest.collector.microstructure_service.get_summary", lambda db: {}
    )
    ctx = SimpleNamespace(facts={})
    DigestDataCollector(db_session)._collect_fund_flow(ctx)
    assert "沪（样本 0 只）—" in ctx.facts["fund_flow"]
    assert "深（样本 2 只）+0.00 亿" in ctx.facts["fund_flow"]


def test_no_current_date_or_inferred_totals_without_a_source(db_session):
    empty = list_market_fund_flow(None, 30, db_session)
    assert empty.trade_date is None
    db_session.add_all([individual("600001.SH", 42), individual("000001.SZ", 100)])
    db_session.commit()
    item = list_market(db_session, trade_date=DAY)["items"][0]
    assert item["total_main_net_inflow"] is None and item["total_main_net_pct"] is None
    assert item["sh_sample_count"] == item["sz_sample_count"] == 1
    assert item["sh_main_net_inflow"] == 42 and item["sz_main_net_inflow"] == 100


def test_explicit_market_values_are_not_labeled_with_unrelated_sample_counts(db_session):
    db_session.add_all(
        [
            individual("000001.SZ", 400),
            MarketFundFlow(
                market="SZ", trade_date=DAY, source="direct", main_net_inflow=12, main_net_pct=2.3
            ),
        ]
    )
    db_session.commit()
    item = list_market(db_session)["items"][0]
    assert item["sz_main_net_inflow"] == 12 and item["sz_sample_count"] is None
    assert item["sz_main_net_pct"] == 2.3


def test_weekday_missing_exchange_is_partial_and_does_not_repeat_requests(db_session, monkeypatch):
    db_session.add_all([individual("000001.SZ", 10), individual("000002.SZ", None)])
    db_session.commit()
    job = MarketFundFlowPipeline(db_session, target_date=DAY)
    calls = []

    def fetch(*, days):
        calls.append(days)
        return [{"trade_date": DAY, "main_net_inflow": 100}]

    monkeypatch.setattr(job._ff_provider, "fetch_market_fund_flow", fetch)
    monkeypatch.setattr(job, "_upsert_market", len)
    result = job.run_with_retry(max_attempts=2)
    assert result.success and result.warnings
    assert len(calls) == 1
    assert job._log.status == "partial" and job._log.records_count == 2
    assert job._log.extra_data["sample_counts"][DAY.isoformat()] == {"SH": 0, "SZ": 1}


def test_undated_quote_must_not_acquire_today_or_fan_out(db_session):
    from unittest.mock import patch

    from app.data.pipelines.fund_flow import FundFlowPipeline

    job = FundFlowPipeline(db_session, DAY)
    with (
        patch.object(job, "_fetch_fallback_candidates", return_value=["000001.SZ", "000002.SZ"]),
        patch("app.data.pipelines.fund_flow.EastMoneyFundFlowProvider") as cls,
    ):
        cls.supports_dated_realtime_flow = False
        assert job._fetch_individual_fallback() == []
        cls.assert_not_called()
        cls.supports_dated_realtime_flow = True
        api = cls.return_value
        api.fetch_realtime_quote.return_value = {"main_net_inflow": 3}
        assert job._fetch_individual_fallback() == []
        assert api.fetch_realtime_quote.call_count == 1
        assert any("undated" in m for m in job.sub_task_warnings)


def test_isolate_only_legacy_quote_signature_and_matching_scores(db_session):
    from app.data.pipelines.fund_flow import FundFlowPipeline
    from app.models.fund_flow import FlowSignal
    from app.services.fund_flow_service import list_individual, list_signals

    suspicious = individual("000001.SZ", 3)
    suspicious.source = "eastmoney"
    valid = individual("000002.SZ", 3)
    valid.source = "push2delay"
    direct = individual("000003.SZ", 3)
    direct.source = "eastmoney"
    direct.large_net = 2
    db_session.add_all([suspicious, valid, direct])
    db_session.add_all(
        [
            FlowSignal(ts_code=r.ts_code, trade_date=DAY, main_net_inflow=3, composite_score=8)
            for r in [suspicious, valid, direct]
        ]
    )
    db_session.commit()
    item = list_market(db_session, trade_date=DAY)["items"][0]
    assert item["excluded_count"] == 1 and item["sz_sample_count"] == 2
    assert item["sz_main_net_inflow"] == 6
    for query in [list_individual, list_signals]:
        result = query(db_session, trade_date=DAY)
        assert result["total"] == 2
        assert {r["ts_code"] for r in result["items"]} == {valid.ts_code, direct.ts_code}
        assert query(db_session, ts_code=suspicious.ts_code)["items"] == []
    assert (
        db_session.query(IndividualFundFlow).count() == 3
        and db_session.query(FlowSignal).count() == 3
    )
    assert len(FundFlowPipeline(db_session, DAY)._fetch_main_map(DAY)) == 2
    assert (
        MarketFundFlowPipeline(db_session, DAY)._aggregate_individual(DAY, ".SZ")["main_net_inflow"]
        == 6
    )


def test_sparse_market_rerun_preserves_prior_dated_observation(db_session):
    from app.models.fund_flow import MarketFundFlow

    job = MarketFundFlowPipeline(db_session, target_date=DAY)
    row = {"trade_date": DAY, "market": "ALL", "source": "akshare"}
    assert job._upsert_market([{**row, "main_net_inflow": 3}]) == 1
    assert job._upsert_market([row]) == 0
    assert db_session.query(MarketFundFlow).one().main_net_inflow == 3


def test_default_market_can_advance_on_local_evidence_without_carrying_a_total(db_session, monkeypatch):
    monkeypatch.setattr("app.services.fund_flow_service._shanghai_today", lambda: DAY)
    prior = DAY - timedelta(days=1)
    db_session.add_all([
        MarketFundFlow(trade_date=prior, market="ALL", source="akshare", main_net_inflow=42),
        individual("920001.BJ", 9),
        individual("600001.SH", None),
        individual("000011.SZ", 4, DAY + timedelta(days=1)),
        IndividualFundFlow(ts_code="600002.SH", trade_date=DAY, source="eastmoney", main_net_inflow=2),
    ])
    db_session.commit()
    assert list_market(db_session)["items"][0]["trade_date"] == prior.isoformat()
    db_session.add(individual("000001.SZ", 0))
    db_session.commit()
    current = MarketFundFlowOut.model_validate(list_market_fund_flow(None, 30, db_session))
    assert current.trade_date == DAY
    assert current.total_main_net_inflow is None and current.total_main_net_pct is None
    assert current.sz_main_net_inflow == 0 and current.sz_sample_count == 1
    assert current.sh_main_net_inflow is None and current.sh_sample_count == 0
    assert list_market(db_session, trade_date=prior)["items"][0]["total_main_net_inflow"] == 42
    assert db_session.query(MarketFundFlow).count() == 1


def test_latest_verified_sample_is_readable_without_any_market_rows(db_session, monkeypatch):
    monkeypatch.setattr("app.services.fund_flow_service._shanghai_today", lambda: DAY)
    db_session.add(individual("600001.SH", 11))
    db_session.commit()
    item = list_market(db_session)["items"][0]
    assert item["trade_date"] == DAY.isoformat()
    assert item["sh_main_net_inflow"] == 11 and item["total_main_net_inflow"] is None
