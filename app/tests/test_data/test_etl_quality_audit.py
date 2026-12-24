"""Offline regression tests for historical snapshots and ETL run quality."""

from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock

import pandas as pd
import pytest

from app.data.pipelines import fund_flow
from app.data.pipelines.base import ETLPipeline
from app.data.pipelines.cninfo_reports import CninfoReportsPipeline
from app.data.providers.cninfo_provider import CninfoProvider
from app.models.etl import ETLLog
from app.services.cninfo_report_service import CninfoReportService

DAY = date(2026, 12, 23)
PREV = date(2026, 12, 22)


class Daily(ETLPipeline):
    job_name = "quality_test"

    def extract(self):
        return self.frame

    def load(self, data):
        return self.loader(data)


@pytest.fixture
def pipeline(db_session, monkeypatch):
    monkeypatch.setattr("app.core.database.SessionLocal", MagicMock())
    monkeypatch.setattr("app.services.notification_service.NotificationService", MagicMock())
    daily = Daily(SimpleNamespace(name="akshare"), db_session)
    daily.target_date = DAY
    daily._expected_codes = ["A", "B"]
    daily.frame = pd.DataFrame(
        [{"etf_code": "A", "trade_date": DAY, "open": 1, "high": 1, "low": 1, "close": 1}]
    )
    daily.loader = MagicMock(return_value=1)
    return daily


@pytest.mark.parametrize("empty_at", ["extract", "load"])
def test_empty_does_not_succeed(pipeline, empty_at):
    if empty_at == "extract":
        pipeline.frame = pipeline.frame.head(0)
    else:
        pipeline.loader.return_value = 0
    result = pipeline.run()
    assert not result.success
    assert result.error
    assert pipeline._log.status == "failed"
    assert pipeline._log.extra_data["quality"] == f"empty_{empty_at}"
    if empty_at == "extract":
        pipeline.loader.assert_not_called()


def test_market_closed_no_work_and_incomplete_coverage(pipeline):
    frame = pipeline.frame
    pipeline.frame = frame.head(0)
    pipeline.target_date = date(2026, 12, 20)
    assert pipeline.run().quality == "market_closed"
    assert pipeline._log.status == "skipped"
    pipeline.target_date = DAY
    pipeline._expected_codes = []
    assert pipeline.run().quality == "no_work"
    assert pipeline._log.status == "skipped"
    pipeline.frame = frame
    pipeline._expected_codes = ["A", "B"]
    result = pipeline.run()
    assert result.records == 1
    assert pipeline._log.status == "partial"
    assert pipeline._log.extra_data == {
        "date": DAY.isoformat(),
        "source": "akshare",
        "quality": "incomplete_coverage",
        "expected": 2,
        "actual": 1,
        "written": 1,
    }


def test_rollback_before_failed_log_update(pipeline):
    def fail(data):
        pipeline.db.add(ETLLog(job_name=None, status=None))
        pipeline.db.flush()

    pipeline.loader.side_effect = fail
    assert not pipeline.run().success
    assert pipeline._log.status == "failed"
    assert pipeline._log.extra_data["quality"] == "load_error"


def test_historical_flow_uses_only_matching_dated_source(db_session, monkeypatch):
    monkeypatch.setattr(fund_flow, "_shanghai_today", lambda: DAY)
    pipeline = fund_flow.FundFlowPipeline(db_session, PREV)
    pipeline._ff_provider = MagicMock()
    pipeline._etf_provider = MagicMock()
    pipeline._signals_provider = MagicMock()
    matched = {"sector_type": "行业", "trade_date": PREV}
    pipeline._ff_provider.fetch_sector_history.return_value = [
        matched,
        {"sector_type": "行业", "trade_date": DAY},
        {"sector_type": "行业"},
    ]
    write = MagicMock(return_value=1)
    monkeypatch.setattr(pipeline, "_upsert_sector", write)
    result = pipeline.run()
    assert result.records == 1
    assert pipeline._log.status == "partial"
    assert pipeline._log.extra_data["actual"] == 1
    write.assert_called_once_with([matched])
    pipeline._ff_provider.fetch_individual_rank.assert_not_called()
    pipeline._ff_provider.fetch_sector_rank.assert_not_called()
    assert not pipeline._etf_provider.method_calls
    assert not pipeline._signals_provider.method_calls


def test_daily_snapshots_refuse_mixed_dates(db_session, monkeypatch):
    monkeypatch.setattr(fund_flow, "_shanghai_today", lambda: DAY)
    pipeline = fund_flow.FundFlowPipeline(db_session, DAY)
    pipeline._ff_provider = MagicMock()
    valid = {"ts_code": "ABC", "trade_date": DAY, "price": 1}
    stale = {"ts_code": "ABC", "trade_date": PREV, "price": 2}
    pipeline._ff_provider.fetch_individual_rank.return_value = [valid, stale]
    individual = MagicMock(return_value=1)
    monkeypatch.setattr(pipeline, "_upsert_individual", individual)
    assert pipeline._run_individual() == 1
    individual.assert_called_once_with([valid])
    monkeypatch.setattr(pipeline._etf_provider, "fetch_etf_spot", lambda: [valid])
    monkeypatch.setattr(pipeline._etf_provider, "fetch_etf_fund_daily", lambda: [stale])
    etf = MagicMock(return_value=1)
    monkeypatch.setattr(pipeline, "_upsert_etf", etf)
    assert pipeline._run_etf() == 1
    assert etf.call_args.args[0][0]["price"] == 1
    assert stale["trade_date"] == PREV


@pytest.mark.parametrize(
    "body",
    [
        {"announcements": []},
        {"announcements": [], "totalAnnouncement": 1},
        {"announcements": None, "totalAnnouncement": 0, "hasMore": True},
        {
            "announcements": [{"secCode": "ABC", "announcementId": "1", "announcementTime": 100}],
            "totalAnnouncement": 2,
            "hasMore": False,
        },
    ],
)
def test_incomplete_cninfo_page_is_failure(monkeypatch, body):
    provider = CninfoProvider()
    monkeypatch.setattr(provider, "_post_form", lambda *a, **kw: body)
    with pytest.raises(RuntimeError, match="incomplete"):
        provider.fetch_market_reports(PREV, DAY)


def test_cninfo_verified_no_change_and_failure(db_session, monkeypatch):
    monkeypatch.setattr(
        "app.services.cninfo_report_service.get_all_org_id_universe", lambda: ["ABC.SH"]
    )
    provider = CninfoProvider()
    service = CninfoReportService(db_session, provider)
    pipeline = CninfoReportsPipeline(db_session, service=service)
    post = MagicMock(return_value={"announcements": None, "totalAnnouncement": 0})
    monkeypatch.setattr(provider, "_post_form", post)
    result = pipeline.run()
    assert post.call_count == 4 and result.quality == "no_matching_reports"
    assert pipeline._log.status == "skipped"
    post.side_effect = RuntimeError("cninfo HTTP 403")
    result = pipeline.run()
    assert not result.success and "403" in result.error
    assert pipeline._log.status == "failed"
    assert pipeline._log.extra_data["quality"] == "scan_failed"
    assert pipeline._log.extra_data["expected"] is None


def test_cninfo_unverified_zero_and_failed_write(db_session, monkeypatch):
    service = MagicMock()
    service.refresh_market_reports.return_value = 0
    pipeline = CninfoReportsPipeline(db_session, service=service)
    assert not pipeline.run().success
    assert pipeline._log.status == "failed"
    service.market_scan_counts = {"expected": 1, "actual": 0, "scanned": 3}
    assert not pipeline.run().success
    assert pipeline._log.extra_data["expected"] == 1


@pytest.mark.parametrize("target", [date(2026, 12, 24), date(1980, 1, 2)])
def test_bad_flow_target_closes_log(db_session, monkeypatch, target):
    monkeypatch.setattr(fund_flow, "_shanghai_today", lambda: DAY)
    pipeline = fund_flow.FundFlowPipeline(db_session, target)
    result = pipeline.run()
    assert not result.success
    assert result.quality in {"future_date", "calendar_unavailable"}
    assert pipeline._log.status == "failed"
