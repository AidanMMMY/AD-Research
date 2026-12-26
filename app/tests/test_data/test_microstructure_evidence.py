"""A partial collection is not evidence for a complete market."""
from datetime import date

import akshare as ak
import pandas as pd
import pytest

from app.data.pipelines import microstructure as micro
from app.services.microstructure_service import get_summary

DAY = date(2026, 12, 25)


@pytest.mark.parametrize(
    ("counts", "trading", "status", "ok"),
    [
        ((None, 1, 2, 0), True, "partial", True),
        ((None, None, None, None), True, "failed", False),
        ((0, 0, 0, 0), False, "skipped", True),
        ((0, 0, 0, 0), True, "partial", False),
        ((1, 1, 0, 1), True, "partial", True),
        ((1, 2, 3, 4), True, "success", True),
    ],
)
def test_subtask_isolation(monkeypatch, db_session, counts, trading, status, ok):
    pipeline = micro.MicrostructurePipeline(db_session, DAY)
    monkeypatch.setattr(micro, "is_trading_day", lambda d: trading)

    def fail():
        raise RuntimeError("private upstream response")

    names = ("lhb", "hsgt", "margin", "restricted")
    for name, n in zip(names, counts, strict=True):
        monkeypatch.setattr(pipeline, f"_run_{name}", fail if n is None else lambda n=n: n)
    result = pipeline.run()
    assert result.success is ok
    assert pipeline._log.status == result.quality == status
    assert pipeline._log.extra_data["failed"] == [
        name for name, n in zip(names, counts, strict=True) if n is None
    ]
    assert pipeline._log.records_count == sum(n or 0 for n in counts)
    assert "private" not in str(pipeline._log.error_msg)
    assert "private" not in str(result)


def test_only_dated_financing_samples_and_latest_real_observation(monkeypatch, db_session):
    pipeline = micro.MicrostructurePipeline(db_session, DAY)
    monkeypatch.setattr(micro, "is_trading_day", lambda d: True)
    sample = {"信用交易日期": 20261225, "标的证券简称": "样本", "融资余额": "1,500", "融券余量": 9}
    frame = pd.DataFrame([
        {**sample, "标的证券代码": "600000"},
        {**sample, "标的证券代码": "600001", "信用交易日期": "2026-12-25", "融资余额": 0},
        {**sample, "标的证券代码": "600002", "信用交易日期": 20261224},
        {**sample, "标的证券代码": "600003", "融资余额": "NaN"},
        {**sample, "标的证券代码": "000001"},
    ])
    monkeypatch.setattr(ak, "stock_margin_detail_sse", lambda date: frame)
    assert pipeline._run_margin() == 2
    assert pipeline._run_margin() == 2
    assert micro._to_margin_upserts([sample], "SZSE") == []
    pipeline._upsert_hsgt(micro._to_hsgt_upserts([
        {"交易日": 20261224, "板块": "沪股通", "资金方向": "北向", "资金净流入": 1}
    ]))
    summary = get_summary(db_session)
    assert summary["as_of"] == DAY
    assert summary["margin"] == {
        "samples": 2, "exchanges": ["SSE"], "trade_date": DAY.isoformat(),
        "total_financing_balance": 1500, "total_securities_balance": None,
    }


def test_northbound_coverage_by_field():
    sh = {"交易日": DAY, "资金方向": "北向", "板块": "沪股通", "资金净流入": 5, "当日资金余额": 0}
    sz = {**sh, "板块": "深股通", "资金净流入": None, "当日资金余额": 2}
    assert len(micro._to_hsgt_upserts([sh, sh])) == 1
    both = micro._to_hsgt_upserts([sh, sz])[-1]
    assert both["type"] == "北向" and both["net_amount"] is None and both["balance"] == 200_000_000
    with pytest.raises(ValueError, match="conflicting"):
        micro._to_hsgt_upserts([sh, {**sh, "资金净流入": 7}])

def test_connect_units_and_zero_quality(db_session, monkeypatch):
    pipeline = micro.MicrostructurePipeline(db_session, DAY)
    row = {"交易日": DAY, "资金方向": "北向", "板块": "沪股通", "资金净流入": 0}
    other = {**row, "板块": "深股通"}
    assert micro._to_hsgt_upserts([{**row, "资金净流入": -1.25}, other])[-1]["net_amount"] == -125_000_000
    monkeypatch.setattr(ak, "stock_hsgt_fund_flow_summary_em", lambda: pd.DataFrame([row, other]))
    for name in ("lhb", "margin", "restricted"):
        monkeypatch.setattr(pipeline, f"_run_{name}", lambda: 1)
    result = pipeline.run()
    assert result.quality == "partial"
    assert any("all-zero" in warning for warning in result.warnings)
    assert pipeline._log.extra_data["counts"]["hsgt"] == 3
