"""Tests for the ResearchReportsPipeline and the fetch/upsert split in
:class:`ResearchReportService`.

Regression context: the daily ``research_reports_daily`` job used to fail
every run with ``'int' object is not iterable`` because
``ResearchReportsPipeline.extract()`` called
``ResearchReportService.fetch_recent_reports()`` — a method that upserts
internally and returns a row *count* (int) — and then ``transform()``
called ``list()`` on that int.  The service now exposes a fetch-only
``fetch_recent_report_rows()`` used by the pipeline, while
``fetch_recent_reports()`` keeps its fetch+upsert contract.
"""

from datetime import date
from unittest.mock import MagicMock, patch

import pytest

from app.data.pipelines.research_reports import ResearchReportsPipeline
from app.models.etf import ETFInfo
from app.models.research_report import ResearchReport
from app.services.research_report_service import ResearchReportService

SAMPLE_ROWS = [
    {
        "ts_code": "600519.SH",
        "name": "贵州茅台",
        "title": "贵州茅台：季报点评",
        "org_name": "中信证券",
        "industry": "食品饮料",
        "publish_date": date(2026, 7, 15),
        "rating": "买入",
        "pdf_url": "https://example.com/a.pdf",
        "raw": {"source": "mock"},
    },
    {
        "ts_code": "000001.SZ",
        "name": "平安银行",
        "title": "平安银行：深度报告",
        "org_name": "国泰君安",
        "industry": "银行",
        "publish_date": date(2026, 7, 16),
        "rating": "增持",
        "pdf_url": "https://example.com/b.pdf",
        "raw": {"source": "mock"},
    },
]


def _seed_active_ashare_stocks(db_session, codes=("600519.SH", "000001.SZ")):
    for code in codes:
        db_session.add(
            ETFInfo(
                code=code,
                name=f"Stock {code}",
                market="A股",
                instrument_type="STOCK",
                status="active",
            )
        )
    db_session.commit()


def _make_pipeline(db_session, provider_rows):
    """Build a pipeline whose EastMoney provider returns ``provider_rows``."""
    provider = MagicMock()
    provider.name = "eastmoney_research"
    provider.fetch_for_codes.return_value = provider_rows
    with patch(
        "app.data.pipelines.research_reports.EastMoneyResearchProvider",
        return_value=provider,
    ):
        pipeline = ResearchReportsPipeline(db_session)
    return pipeline, provider


def test_pipeline_run_upserts_records(db_session):
    """Full extract -> transform -> load run succeeds and writes rows.

    This is the exact path that used to crash with
    ``'int' object is not iterable`` in production.
    """
    _seed_active_ashare_stocks(db_session)
    pipeline, provider = _make_pipeline(db_session, SAMPLE_ROWS)

    result = pipeline.run()

    assert result.success is True
    assert result.error is None
    assert result.records == 2
    provider.fetch_for_codes.assert_called_once()
    rows = db_session.query(ResearchReport).all()
    assert {r.ts_code for r in rows} == {"600519.SH", "000001.SZ"}
    assert all(r.source == "eastmoney" for r in rows)


def test_extract_returns_list_and_does_not_persist(db_session):
    """``extract()`` must return a list of row dicts (never an int) and
    must not write to the DB — persistence belongs to ``load()``."""
    _seed_active_ashare_stocks(db_session)
    pipeline, _ = _make_pipeline(db_session, SAMPLE_ROWS)

    records = pipeline.extract()

    assert isinstance(records, list)
    assert records == SAMPLE_ROWS
    assert db_session.query(ResearchReport).count() == 0


def test_pipeline_run_handles_empty_provider_rows(db_session):
    """No upstream rows -> success with 0 records (keeps scheduler green)."""
    _seed_active_ashare_stocks(db_session)
    pipeline, _ = _make_pipeline(db_session, [])

    result = pipeline.run()

    assert result.success is True
    assert result.records == 0
    assert db_session.query(ResearchReport).count() == 0


def test_pipeline_run_is_idempotent(db_session):
    """Re-running the same batch updates in place instead of duplicating."""
    _seed_active_ashare_stocks(db_session)
    pipeline, _ = _make_pipeline(db_session, SAMPLE_ROWS)
    assert pipeline.run().success is True

    pipeline2, _ = _make_pipeline(db_session, SAMPLE_ROWS)
    result = pipeline2.run()

    assert result.success is True
    assert db_session.query(ResearchReport).count() == 2


def test_fetch_recent_reports_still_upserts_and_returns_count(db_session):
    """The legacy fetch+upsert entry point keeps its int-return contract."""
    _seed_active_ashare_stocks(db_session)
    provider = MagicMock()
    provider.fetch_for_codes.return_value = SAMPLE_ROWS
    service = ResearchReportService(db_session, provider=provider)

    written = service.fetch_recent_reports(limit=200)

    assert written == 2
    assert db_session.query(ResearchReport).count() == 2


def test_fetch_recent_report_rows_empty_universe(db_session):
    """No active A-share stocks -> empty list, provider never called."""
    provider = MagicMock()
    service = ResearchReportService(db_session, provider=provider)

    assert service.fetch_recent_report_rows(limit=200) == []
    provider.fetch_for_codes.assert_not_called()


# ---------------------------------------------------------------------------
# 2026-10-12 token governance: summarize slow-call acceptance + attempts cap
# ---------------------------------------------------------------------------

_LLM_OK_JSON = (
    '{"summary": "中信证券点评贵州茅台季报。", '
    '"key_points": ["季报点评", "食品饮料"], "target_price": 1800.0}'
)


def _seed_report(db_session, *, title="贵州茅台：季报点评") -> ResearchReport:
    report = ResearchReport(
        ts_code="600519.SH",
        name="贵州茅台",
        title=title,
        org_name="中信证券",
        industry="食品饮料",
        publish_date=date(2026, 10, 10),
        rating="买入",
        source="eastmoney",
    )
    db_session.add(report)
    db_session.commit()
    db_session.refresh(report)
    return report


class _FakeChatProvider:
    def __init__(self, content=_LLM_OK_JSON, *, delay=0.0, fail=False):
        self.content = content
        self.delay = delay
        self.fail = fail
        self.calls = 0
        self.is_available = True

    def chat(self, messages, system=None, **kwargs):
        self.calls += 1
        if self.fail:
            raise RuntimeError("boom")
        if self.delay:
            import time as _t

            _t.sleep(self.delay)
        return self.content


def _patch_provider(monkeypatch, provider):
    monkeypatch.setattr("app.services.llm.get_llm_provider", lambda *a, **k: provider)


def test_summarize_slow_call_result_kept(db_session, monkeypatch):
    """A slow LLM call's result must be USED, not discarded — the
    2026-10-12 fix. MiniMax's normal latency under load is 30-160s; the
    old ">5s discard" rule burned 100% of the tokens it spent and left
    the row to be retried forever. There is no wall-clock gate anymore,
    so a valid response is always persisted."""
    report = _seed_report(db_session)
    provider = _FakeChatProvider()
    _patch_provider(monkeypatch, provider)

    service = ResearchReportService(db_session)
    summary = service.summarize_with_deepseek(report.id)

    assert summary == "中信证券点评贵州茅台季报。"
    db_session.refresh(report)
    assert report.summary == "中信证券点评贵州茅台季报。"
    assert report.key_points == ["季报点评", "食品饮料"]
    assert report.target_price is None
    assert report.summary_attempts == 1


def test_summarize_increments_attempts_on_failure(db_session, monkeypatch):
    """Every LLM-bound try accrues an attempt, even when the call fails."""
    report = _seed_report(db_session)
    provider = _FakeChatProvider(fail=True)
    _patch_provider(monkeypatch, provider)

    service = ResearchReportService(db_session)
    out = service.summarize_with_deepseek(report.id)

    assert out == ""
    db_session.refresh(report)
    assert report.summary is None
    assert report.summary_attempts == 1


def test_pending_reports_excludes_capped_rows(db_session, monkeypatch):
    """Rows at the attempts cap leave the batch selection for good."""
    capped = _seed_report(db_session, title="已经失败 3 次的研报")
    capped.summary_attempts = 3
    fresh = _seed_report(db_session, title="平安银行：深度报告")
    db_session.commit()

    provider = _FakeChatProvider()
    _patch_provider(monkeypatch, provider)

    service = ResearchReportService(db_session)
    done = service.summarize_pending_reports(batch_size=20)

    assert done == 1
    db_session.refresh(capped)
    db_session.refresh(fresh)
    assert capped.summary is None  # never picked up
    assert capped.summary_attempts == 3  # untouched
    assert fresh.summary is not None


def test_report_window_covers_full_universe_over_year_boundary():
    from datetime import timedelta

    from app.services.research_report_service import _report_window

    codes = [str(n) for n in range(5603)]
    day = date(2026, 12, 31)
    windows = [_report_window(codes, day + timedelta(days=n), 200) for n in range(29)]
    assert all(len(set(items)) == len(items) == 200 for items in windows)
    assert all(set(a).isdisjoint(b) for a, b in zip(windows, windows[1:], strict=False))
    assert set().union(*windows) == set(codes)
    assert _report_window(codes, day, 200) == windows[0]
    assert _report_window(codes, day, 0) == []
    assert _report_window([], day, 200) == []
    assert _report_window(codes[:3], day, 200) == codes[:3]


def test_report_batch_distinguishes_empty_and_refused_without_retry(db_session):
    from types import SimpleNamespace

    _seed_active_ashare_stocks(db_session, ("600519.SH", "000001.SZ", "600002.SH"))
    job = ResearchReportsPipeline(db_session)
    upstream = MagicMock()
    job.provider._ak = upstream
    refused = RuntimeError()
    refused.response = SimpleNamespace(status_code=429)
    upstream.stock_research_report_em.side_effect = [None, refused]
    result = job.run_with_retry(max_attempts=2)
    assert result.success and result.warnings and job._log.status == "partial"
    assert upstream.stock_research_report_em.call_count == 2
    assert job._log.extra_data["symbols"] == {
        "attempted": 2,
        "failed": 1,
        "with_reports": 0,
        "empty": 1,
        "stopped_http": 429,
    }
    refused.response.status_code = 403
    upstream.stock_research_report_em.side_effect = refused
    result = job.run_with_retry(max_attempts=2)
    assert not result.success and result.defer_retry and job._log.status == "failed"
    assert upstream.stock_research_report_em.call_count == 3
    assert job._log.extra_data["symbols"]["stopped_http"] == 403
    upstream.stock_research_report_em.side_effect = [None, None, None]
    assert job.run().success and job._log.status == "success"
    assert job._log.extra_data["symbols"]["empty"] == 3
    assert "stopped_http" not in job._log.extra_data["symbols"]


@pytest.mark.parametrize("value", [None, {}, ["x"], "  ", "目标价为一百元", "预计增长12%"])
def test_metadata_guide_rejects_invalid_claims(db_session, monkeypatch, value):
    import json

    report = _seed_report(db_session)
    report.target_price = 123
    db_session.commit()
    provider = _FakeChatProvider(json.dumps({"summary": value, "target_price": 456}))
    _patch_provider(monkeypatch, provider)
    service = ResearchReportService(db_session)
    assert service.summarize_pending_reports() == 0
    db_session.refresh(report)
    assert report.summary is None and report.target_price == 123
    assert report.key_points is None and report.summary_attempts == 1


def test_guide_reuses_cache_and_records_only_persisted_output(db_session, monkeypatch):
    from app.services.llm import trial

    report = _seed_report(db_session)
    report.target_price = 123
    db_session.commit()
    provider = _FakeChatProvider(
        '{"summary":"季报点评","key_points":[{}, "食品饮料","目标价上调","涨幅20%"],"target_price":456}'
    )
    _patch_provider(monkeypatch, provider)
    monkeypatch.setattr(trial, "request_kind", lambda: "report_summary")
    output = MagicMock()
    monkeypatch.setattr(trial, "record_output", output)
    service = ResearchReportService(db_session)
    with patch("app.services.research_report_service.cache_delete") as invalidate:
        assert service.summarize_pending_reports() == 1
        invalidate.assert_called_once_with(f"research_reports:detail:{report.id}")
    output.assert_called_once_with("report_summary", 1, 1)
    assert service.summarize_with_deepseek(report.id) == "季报点评"
    assert provider.calls == 1
    db_session.refresh(report)
    assert report.target_price == 123 and report.key_points == ["食品饮料"]


def test_deferred_local_slot_does_not_exhaust_report(db_session, monkeypatch):
    from app.services.llm import trial

    report = _seed_report(db_session)
    report.summary_attempts = 2
    db_session.commit()
    provider = _FakeChatProvider()
    provider.chat = MagicMock(side_effect=trial.SlotDeferred(busy=True))
    _patch_provider(monkeypatch, provider)
    assert ResearchReportService(db_session).summarize_pending_reports() == 0
    db_session.refresh(report)
    assert report.summary_attempts == 2 and report.summary is None


def test_guide_filter_blank_values_and_stable_sort(db_session):
    for title, summary in [("空值", None), ("空白", " \n\t　"), ("有效", "季报")]:
        row = _seed_report(db_session, title=title)
        row.summary = summary
        if summary == "季报":
            row.target_price = 100
    db_session.commit()
    service = ResearchReportService(db_session)
    assert service.list_reports(has_summary=True)["total"] == 1
    empty = service.list_reports(has_summary=False)
    assert empty["total"] == 2 and all(r["summary"] is None for r in empty["items"])
    for direction in ("asc", "desc"):
        rows = service.list_reports(sort_by="target_price", sort_dir=direction)["items"]
        assert [r["title"] for r in rows] == ["有效", "空白", "空值"]


def test_schema_ambiguity_stays_failed_and_never_logs_field_values(db_session, caplog):
    _seed_active_ashare_stocks(db_session, ("600519.SH", "000001.SZ", "600002.SH"))
    job = ResearchReportsPipeline(db_session)
    upstream = MagicMock()
    job.provider._ak = upstream
    upstream.stock_research_report_em.side_effect = [
        KeyError("infoCode"), KeyError("do-not-store"), None,
    ]
    job.run()
    stats = job._log.extra_data["symbols"]
    assert stats["failed"] == 2 and stats["empty"] == 1
    assert stats["missing_info_code"] == stats["missing_other_field"] == 1
    assert "do-not-store" not in str(stats) + caplog.text
    assert upstream.stock_research_report_em.call_count == 3
