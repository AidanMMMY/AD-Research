"""Ranking ingestion must distinguish source failure from a genuine match."""

from unittest.mock import Mock

import pandas as pd
import pytest

from app.data.pipelines.search_trends import SearchTrendsPipeline
from app.models.search_trends import SearchTrend
from app.services import search_index_service as service


def test_a_leading_rank_is_valid_and_a_miss_is_not_zero(monkeypatch):
    frame = pd.DataFrame({"股票简称": ["贵州茅台", "宁德时代"]})
    monkeypatch.setattr(service, "_fetch_xueqiu_df", lambda slot: frame)
    assert service.fetch_baidu_index("贵州茅台")[0]["value"] == 9999
    assert service.fetch_google_trends("宁德时代")[0]["rank"] == 2
    assert service.fetch_baidu_index("unmatched") == []


@pytest.mark.parametrize("frame", [None, pd.DataFrame(), pd.DataFrame({"wrong": [1]})])
def test_unavailable_ranking_fails_once_per_slot(db_session, monkeypatch, frame):
    fetch = Mock(return_value=frame)
    monkeypatch.setattr(service, "_fetch_xueqiu_df", fetch)
    job = SearchTrendsPipeline(db_session)
    result = job.run()
    assert not result.success and job._log.status == "failed"
    assert fetch.call_count == 2
    assert result.records == 0
    assert db_session.query(SearchTrend).count() == 0


def test_partial_run_preserves_success_and_never_overwrites_it_with_zero(db_session, monkeypatch):
    frame = pd.DataFrame({"股票简称": ["宁德时代"]})
    monkeypatch.setattr(service, "_fetch_xueqiu_df", lambda slot: frame if slot == "follow" else None)
    monkeypatch.setattr(
        "app.data.pipelines.search_trends.today_partial_keywords",
        lambda registry: {"baidu": ["宁德时代"], "google": ["宁德时代"]},
    )
    job = SearchTrendsPipeline(db_session)
    result = job.run()
    assert result.success and result.records == 1 and result.warnings
    assert job._log.status == "partial"
    monkeypatch.setattr(service, "_fetch_xueqiu_df", lambda slot: pd.DataFrame({"name": ["miss"]}))
    retry = SearchTrendsPipeline(db_session)
    assert not retry.run().success
    assert retry._log.status == "partial"
    saved = db_session.query(SearchTrend).one()
    assert saved.value == 9999 and saved.proxy_quality == "low"


def test_rate_limit_is_not_retried(monkeypatch):
    import akshare as ak

    exc = RuntimeError("limited")
    exc.response = Mock(status_code=429)
    fetch = Mock(side_effect=exc)
    monkeypatch.setattr(ak, "stock_hot_follow_xq", fetch)
    monkeypatch.setattr(service, "_XQ_FOLLOW_CACHE", {"data": None, "ts": 0})
    with pytest.raises(service.RankingUnavailable, match="http_429"):
        service.fetch_baidu_index("test")
    fetch.assert_called_once()
