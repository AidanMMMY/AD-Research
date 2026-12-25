"""Bound daily ETF retries without losing partial closes or masking feed errors."""

import json
from datetime import date, timedelta
from unittest.mock import Mock

import pandas as pd
import pytest
from requests import HTTPError, Response

from app.data.pipelines.a_share import AShareETLPipeline
from app.data.providers.akshare_provider import AkshareProvider
from app.models.etf import ETFInfo

DAY = date(2026, 12, 25)
PRIOR = DAY - timedelta(days=1)
CODES = ["510300.SH", "159001.SZ", "510050.SH"]


def history(code, day):
    return pd.DataFrame([{"etf_code": code, "trade_date": day, "close": 1.0}])


def refused(status):
    response = Response()
    response.status_code = status
    return HTTPError("provider-private-detail", response=response)


@pytest.fixture
def single_worker(monkeypatch):
    monkeypatch.setattr("app.data.providers.akshare_provider._MAX_WORKERS", 1)
    monkeypatch.setattr("app.data.providers.akshare_provider._API_DELAY", 0)


@pytest.mark.parametrize("status", [401, 403, 429])
def test_access_error_pauses_one_feed_only_within_batch(single_worker, status):
    provider = AkshareProvider()
    provider._fetch_daily_bars_em = Mock(side_effect=refused(status))
    provider._fetch_daily_bars_sina = Mock(side_effect=lambda code, *_: history(code, DAY))
    frame = provider.fetch_daily_bars(CODES, PRIOR, DAY)
    assert provider._fetch_daily_bars_em.call_count == 1
    assert set(frame.etf_code) == set(CODES)
    assert frame.attrs["source_stats"]["eastmoney"] == {f"http_{status}": 1, "skipped": 2}
    assert frame.attrs["source_stats"]["sina"] == {"target": 3}
    assert "provider-private-detail" not in json.dumps(frame.attrs)
    provider._fetch_daily_bars_em = Mock(return_value=history(CODES[0], DAY))
    second = provider.fetch_daily_bars(CODES[:1], PRIOR, DAY)
    assert second.attrs["source_stats"] == {"eastmoney": {"target": 1}}


def test_preferred_sina_does_not_repeat_after_failure(single_worker):
    provider = AkshareProvider(prefer_sina=True)
    provider._fetch_daily_bars_sina = Mock(side_effect=TimeoutError("private"))
    provider._fetch_daily_bars_em = Mock(return_value=pd.DataFrame())
    frame = provider.fetch_daily_bars(CODES[:1], PRIOR, DAY)
    assert frame.empty
    assert frame.attrs["source_stats"] == {"sina": {"timeout": 1}, "eastmoney": {"empty": 1}}


@pytest.fixture
def daily(db_session, monkeypatch, single_worker):
    monkeypatch.setattr("app.core.calendar.is_trading_day", lambda _: True)
    monkeypatch.setattr(
        "app.services.notification_service.NotificationService.send_etl_alert", Mock()
    )
    monkeypatch.setattr("app.data.pipelines.base.time.sleep", Mock())
    for code in CODES:
        db_session.add(
            ETFInfo(code=code, name="Fund", market="A股", instrument_type="ETF", status="active")
        )
    db_session.commit()
    return AShareETLPipeline(db_session, DAY)


@pytest.mark.parametrize("scenario", ["refused", "stale", "transient"])
def test_empty_extraction_is_failed_with_evidence_and_scoped_retry(daily, scenario):
    daily.provider._fetch_daily_bars_em = Mock(side_effect=ConnectionError("hidden"))
    effect = {
        "refused": refused(429),
        "stale": lambda code, *_: history(code, PRIOR),
        "transient": TimeoutError("hidden"),
    }[scenario]
    fallback = daily.provider._fetch_daily_bars_sina = Mock(side_effect=effect)
    result = daily.run_with_retry(max_attempts=2)
    assert not result.success and result.quality == "empty_extract"
    assert daily._log.status == "failed" and daily._log.records_count == 0
    metadata = daily._log.extra_data
    assert "hidden" not in json.dumps(metadata)
    assert metadata["source_stats"]["eastmoney"]["connection"] == 2
    if scenario == "stale":
        assert metadata["source_stats"]["sina"]["older"] == len(CODES)
        assert metadata["latest_observed"] == PRIOR.isoformat()
        assert metadata["defer_retry"] == "only_older_rows"
        assert fallback.call_count == len(CODES)
    elif scenario == "refused":
        assert metadata["defer_retry"] == "access_limited"
        assert fallback.call_count == 1
    else:
        assert "defer_retry" not in metadata
        assert fallback.call_count == 2 * len(CODES)


def test_keep_target_rows_when_mixed_with_stale_or_missing(daily):
    daily.provider._fetch_daily_bars_em = Mock(
        side_effect=[history(CODES[0], PRIOR), history(CODES[1], DAY), pd.DataFrame()]
    )
    daily.provider._fetch_daily_bars_sina = Mock(return_value=pd.DataFrame())
    frame = daily.extract()
    assert list(frame.etf_code) == CODES[1:2]
    assert "defer_retry" not in frame.attrs
    assert frame.attrs["source_stats"]["eastmoney"] == {"older": 1, "target": 1, "empty": 1}


def test_sparse_history_is_not_enough_to_call_the_feed_stale(daily):
    daily.provider._fetch_daily_bars_em = Mock(
        side_effect=[history(CODES[0], PRIOR), pd.DataFrame(), pd.DataFrame()]
    )
    daily.provider._fetch_daily_bars_sina = Mock(return_value=pd.DataFrame())
    frame = daily.extract()
    assert frame.empty and frame.attrs["latest_observed"] == PRIOR.isoformat()
    assert "defer_retry" not in frame.attrs


def test_workers_recheck_the_circuit_after_rate_limit_wait(monkeypatch):
    from threading import Event

    monkeypatch.setattr("app.data.providers.akshare_provider._MAX_WORKERS", 2)
    ready, released = Event(), Event()
    provider = AkshareProvider()
    first = True

    def acquire():
        nonlocal first
        if first:
            first = False
            ready.set()
            released.wait(timeout=2)
        else:
            ready.wait(timeout=2)

    def fallback(code, *_):
        released.set()
        return history(code, DAY)

    monkeypatch.setattr(provider._limiter, "acquire", acquire)
    provider._fetch_daily_bars_em = Mock(side_effect=refused(403))
    provider._fetch_daily_bars_sina = Mock(side_effect=fallback)
    frame = provider.fetch_daily_bars(CODES[:2], PRIOR, DAY)
    assert set(frame.etf_code) == set(CODES[:2])
    assert frame.attrs["source_stats"]["eastmoney"] == {"http_403": 1, "skipped": 1}
