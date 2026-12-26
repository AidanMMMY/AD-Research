"""Regression tests for December production incidents. No external calls."""

from datetime import date, datetime
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest


def test_zhipu_billing_cools_down_but_request_id_does_not():
    from app.services.llm.fallback_provider import is_quota_error
    from app.tests.test_llm_fallback import _ApiError

    exc = _ApiError(429, "rate limit")
    exc.body = {"error": {"code": "1113"}}
    assert is_quota_error(exc)
    assert is_quota_error(_ApiError(429, "余额不足或无可用资源包"))
    assert not is_quota_error(_ApiError(429, "rate limit, request id 1113"))


def test_platform_glm(monkeypatch):
    from app.services.llm import get_llm_provider

    monkeypatch.setenv("LLM_PROVIDER_CHAIN", "glm")
    monkeypatch.setenv("LLM_PROVIDER", "glm")
    monkeypatch.setenv("GLM_API_KEY", "fixture")
    monkeypatch.delenv("GLM_MODEL", raising=False)
    monkeypatch.delenv("GLM_BASE_URL", raising=False)
    with patch("app.services.llm.glm_provider.OpenAI") as client:
        chain = get_llm_provider()
        assert chain.provider_names == ["glm"]
        assert chain._providers[0][1].model == "glm-5.3-flash"
        assert client.call_args.kwargs["base_url"] == "https://open.bigmodel.cn/api/paas/v4"
        assert client.call_args.kwargs["max_retries"] == 0
    monkeypatch.delenv("GLM_API_KEY")
    monkeypatch.setenv("MINIMAX_API_KEY", "fixture")
    assert get_llm_provider().provider_names == []


@pytest.mark.parametrize(
    "when,day", [("2026-12-21 15:30", 21), ("2026-12-21 08:00", 18), ("2026-12-19 16:00", 18)]
)
def test_latest_close(when, day):
    from app.core.scheduler import _latest_a_share_close

    assert _latest_a_share_close(datetime.fromisoformat(when)) == date(2026, 12, day)


def test_sector_by_date():
    from app.data.providers.fund_flow_provider import FundFlowProvider

    row = {
        "trade_date": "20261223",
        "name": "有色",
        "content_type": "行业",
        "net_amount": 301,
        "net_amount_rate": 1.9,
        "buy_elg_amount": 300,
        "buy_lg_amount": 1,
    }
    pro = MagicMock()
    pro.moneyflow_ind_dc.return_value = pd.DataFrame([row, row, dict(row, trade_date="20261222")])
    rows = FundFlowProvider().fetch_sector_history(date(2026, 12, 23), pro=pro)
    assert len(rows) == 1 and rows[0]["main_net_inflow"] == 301
    assert rows[0]["trade_date"] == date(2026, 12, 23)
    assert rows[0]["sector_type"] == "行业"


def test_cninfo_denial_stops_daily_scan(monkeypatch):
    from app.data.providers.cninfo_provider import CninfoProvider

    post = MagicMock(return_value=MagicMock(status_code=403))
    monkeypatch.setattr("app.data.providers.cninfo_provider.requests.post", post)
    with pytest.raises(RuntimeError, match="403"):
        CninfoProvider().fetch_market_reports(date(2026, 12, 1), date(2026, 12, 2))
    assert post.call_count == 1


def test_cninfo_market_scan_normalizes_org_and_period():
    from app.data.providers.cninfo_provider import CninfoProvider

    provider = CninfoProvider()
    item = {
        "orgId": "org",
        "secCode": "600519",
        "announcementId": "1",
        "announcementTime": 1793318400000,
        "adjunctUrl": "doc.pdf",
    }
    empty = {"announcements": None, "totalAnnouncement": 0}
    with patch.object(
        provider, "_post_form", side_effect=[empty, empty, empty, {"announcements": [item]}]
    ) as post:
        rows = provider.fetch_market_reports(date(2026, 10, 30), date(2026, 10, 31))
    assert post.call_count == 4 and len(rows) == 1
    assert rows[0]["fiscal_quarter"] == 3 and rows[0]["org_id"] == "org"


def test_scheduled_signal_defers_until_close_scores_exist(monkeypatch):
    from app.core import scheduler as sched

    monkeypatch.setattr(sched, "SessionLocal", MagicMock())
    monkeypatch.setattr(sched, "_resolve_a_share_target_date", lambda *_: date(2026, 12, 22))
    monkeypatch.setattr(sched, "_latest_a_share_close", lambda: date(2026, 12, 23))
    monkeypatch.setattr(sched, "check_indicator_completion", lambda *_: (True, None))
    monkeypatch.setattr(sched, "_close_scores_ready", lambda *_: False)
    with patch.object(sched, "_schedule_indicator_gate_retry") as retry:
        sched.run_signal_generation(require_close=True)
    assert retry.call_args.kwargs["target_date"] == date(2026, 12, 23)
    assert retry.call_args.kwargs["retry_fn"].keywords["require_close"] is True


def test_cninfo_recent_attempt_coalesces_queued_refresh():
    from contextlib import nullcontext

    from app.tasks import cninfo

    with (
        patch.object(cninfo, "redis_lock", return_value=nullcontext(True)),
        patch.object(cninfo, "get_redis_client") as client,
        patch.object(cninfo, "CninfoReportsPipeline") as pipeline,
    ):
        client.return_value.get.return_value = "failed"
        assert cninfo.refresh_cninfo_reports_daily.run()["skipped"] == "recent attempt"
        pipeline.assert_not_called()


def test_tiingo_configuration_failure_uses_same_yfinance_batch():
    from app.core.exceptions import DataProviderError
    from app.data.pipelines.us_backfill import USHistoricalBackfillPipeline

    job = USHistoricalBackfillPipeline(MagicMock())
    job._get_active_us_codes = MagicMock(return_value=["SPY"])
    job._get_codes_with_price_data = MagicMock(return_value=set())
    job._select_batch = MagicMock(return_value=["SPY"])
    job._record_fetch_results = MagicMock()
    job.provider.fetch_daily_bars = MagicMock(side_effect=DataProviderError("missing key"))
    job._try_yfinance_fallback = MagicMock(
        return_value=pd.DataFrame(
            [{"etf_code": "SPY", "trade_date": date(2026, 12, day)} for day in (24, 25)]
        )
    )
    assert job.extract()["etf_code"].tolist() == ["SPY"]
    job._record_fetch_results.assert_called_once_with(["SPY"], {"SPY"})
