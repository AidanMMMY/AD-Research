"""Offline Yahoo endpoint pressure, output preservation and durable status."""

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from unittest.mock import Mock

import httpx
import pytest
from sqlalchemy.orm import sessionmaker

from app.api.v1.news import _worker_status_row
from app.core import database, redis_client
from app.models.etl import ETLLog
from app.services.news import scheduler_jobs as jobs
from app.services.news.crawler.rate_limiter import AsyncTokenBucket
from app.services.news.sources import yahoo_rss as yahoo

JOB = "news_yahoo_5m"
RSS = """<rss><channel><item><title>First item</title><link>https://example.com/1</link>
<pubDate>Sat, 26 Dec 2026 04:00:00 GMT</pubDate></item></channel></rss>"""


class State:
    def __init__(self):
        self.values = {}
        self.data = {}

    def ttl(self, key):
        return self.values.get(key, -2)

    def set(self, key, value, ex):
        self.values[key] = ex
        self.data[key] = value

    def get(self, key):
        return self.data.get(key)


@pytest.fixture
def polling(monkeypatch, db_session):
    state = State()
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=db_session.get_bind()))
    monkeypatch.setattr(redis_client, "get_redis_client", lambda: state)
    monkeypatch.setattr(jobs, "_write_to_db", lambda rows: len(rows))
    monkeypatch.setattr(yahoo.YahooFinanceCrawler, "_finnhub_key_available", lambda _: False)
    monkeypatch.setattr(yahoo, "AsyncTokenBucket", lambda *a, **kw: AsyncTokenBucket(10000))
    calls = []
    responses = []

    async def request(self, url, params):
        calls.append(params["s"])
        return responses.pop(0)(httpx.Request("GET", url, params={"secret": "DO_NOT_LOG"}))

    monkeypatch.setattr(httpx.AsyncClient, "get", request)

    def poll(*steps):
        responses.extend(steps)
        jobs.run_yahoo_crawl()
        assert not responses
        db_session.expire_all()
        log = db_session.query(ETLLog).order_by(ETLLog.id.desc()).first()
        outcome = _worker_status_row(db_session, JOB, "")
        assert "DO_NOT_LOG" not in str([outcome, log.extra_data, log.error_msg])
        return outcome

    return state, calls, poll


def response(code, text="", retry=None):
    return lambda req: httpx.Response(
        code, request=req, text=text, headers={"Retry-After": retry} if retry else {}
    )


@pytest.mark.parametrize(
    ("code", "delay", "seconds"),
    [(429, "7300", 7300), (429, "60", 3600), (403, None, 86400), (503, "bad", 3600)],
)
def test_shared_backoff_then_natural_recovery(polling, monkeypatch, code, delay, seconds):
    state, calls, poll = polling
    result = poll(response(code, retry=delay))
    assert calls == ["AAPL"]
    assert result["last_status"] == "failed"
    stats = result["last_yahoo"]
    assert (stats["attempted"], stats["errors"], stats["deferred"]) == (1, 1, 16)
    assert stats["http_status"] == code
    assert stats["fallback_missing"] == int(code in (429, 403))
    assert list(state.values.values()) == [seconds]
    for remaining in (300, 1):
        state.values[next(iter(state.values))] = remaining
        result = poll()
        assert result["last_status"] == "skipped"
        assert result["last_yahoo"]["cooldown_seconds"] == remaining
        assert result["last_yahoo"]["http_status"] == code
        assert result["last_yahoo"]["deferred"] == 17
        assert list(state.values.values()) == [remaining]
    assert len(calls) == 1
    state.values.clear()
    monkeypatch.setattr(jobs, "_DEFAULT_US_TICKERS", ["AAPL"])
    quiet = poll(response(200, "<rss><channel/></rss>"))
    assert quiet["last_status"] == "success" and quiet["last_fetched"] == 0
    assert quiet["last_yahoo"]["errors"] == 0 and len(calls) == 2


def test_keep_previous_success_and_http_date(polling):
    state, calls, poll = polling
    future = format_datetime(datetime.now(UTC) + timedelta(hours=2), usegmt=True)
    result = poll(response(200, RSS), response(429, retry=future))
    assert calls == ["AAPL", "TSLA"]
    assert result["last_status"] == "partial"
    assert result["last_records"] == result["last_fetched"] == 1
    assert result["last_yahoo"]["deferred"] == 15
    assert 7190 <= next(iter(state.values.values())) <= 7201


def test_fallback_does_not_hide_429_or_expand_to_other_tickers(polling, monkeypatch):
    _, calls, poll = polling
    provider = Mock()
    provider.fetch_company_news.return_value = [
        {"headline": "Sample", "url": "https://example.com/sample", "datetime": 1735689600}
    ]
    monkeypatch.setattr(yahoo.YahooFinanceCrawler, "_finnhub_key_available", lambda _: True)
    monkeypatch.setattr(yahoo.YahooFinanceCrawler, "_get_finnhub_provider", lambda _: provider)
    result = poll(response(429))
    assert provider.fetch_company_news.call_count == 1
    assert calls == ["AAPL"] and result["last_status"] == "partial"
    assert result["last_yahoo"]["fallback_articles"] == result["last_records"] == 1
    assert poll()["last_status"] == "skipped"
    assert provider.fetch_company_news.call_count == 1


def test_bad_xml_is_not_quiet_or_a_host_block(polling, monkeypatch):
    state, calls, poll = polling
    monkeypatch.setattr(jobs, "_DEFAULT_US_TICKERS", ["AAPL", "MSFT"])
    result = poll(response(200, "<html/>"), response(200, "malformed"))
    assert result["last_status"] == "failed" and result["last_yahoo"]["errors"] == 2
    assert not state.values and len(calls) == 2


def test_no_outbound_when_cooldown_cannot_be_checked(polling):
    state, calls, poll = polling
    state.ttl = Mock(side_effect=RuntimeError("DO_NOT_LOG"))
    result = poll()
    assert not calls
    assert result["last_status"] == "skipped"
    assert result["last_yahoo"]["state_error"] == 1


def test_undated_items_cannot_become_fresh_news(polling, monkeypatch):
    _, calls, poll = polling
    monkeypatch.setattr(jobs, "_DEFAULT_US_TICKERS", ["AAPL"])
    malformed = RSS.replace("Sat, 26 Dec 2026 04:00:00 GMT", "invalid timestamp")
    result = poll(response(200, malformed))
    assert calls == ["AAPL"] and result["last_status"] == "failed"
    assert result["last_fetched"] == result["last_records"] == 0
    assert result["last_yahoo"]["rejected_items"] == 1
    combined = RSS.replace("</channel>", malformed.split("<channel>")[1].split("</rss>")[0])
    result = poll(response(200, combined))
    assert result["last_status"] == "partial" and result["last_records"] == 1


def test_malformed_fallback_is_not_a_recent_article():
    item = {"headline": "Sample", "url": "https://example.com"}
    for timestamp in (None, "", "bad-date", 10**30, float("nan")):
        assert yahoo._finnhub_item_to_article({**item, "datetime": timestamp}, "MSFT") is None


def test_no_sensitive_error_on_fallback_failure(polling, monkeypatch, caplog):
    _, calls, poll = polling
    provider = Mock()
    provider.fetch_company_news.side_effect = RuntimeError("DO_NOT_LOG")
    monkeypatch.setattr(yahoo.YahooFinanceCrawler, "_finnhub_key_available", lambda _: True)
    monkeypatch.setattr(yahoo.YahooFinanceCrawler, "_get_finnhub_provider", lambda _: provider)
    result = poll(response(403))
    assert calls == ["AAPL"] and result["last_status"] == "failed"
    assert result["last_yahoo"]["fallback_errors"] == 1
    assert "DO_NOT_LOG" not in caplog.text


def test_transport_failure_stops_batch(polling):
    state, calls, poll = polling

    def timeout(request):
        raise httpx.ReadTimeout("DO_NOT_LOG", request=request)

    result = poll(timeout)
    assert calls == ["AAPL"] and result["last_status"] == "failed"
    assert result["last_yahoo"]["deferred"] == 16
    assert next(iter(state.values.values())) == 900


@pytest.mark.parametrize("failure", ["provider", "schema"])
def test_real_adapter_errors_differ_from_a_successful_empty_fallback(
    polling, monkeypatch, failure, capsys, caplog
):
    from app.data.providers import finnhub_provider as finnhub

    _, calls, poll = polling
    adapter = Mock(return_value={"unexpected": "DO_NOT_LOG"})
    if failure == "provider":
        adapter.side_effect = finnhub.DataProviderError("DO_NOT_LOG")
    monkeypatch.setattr(finnhub, "_get", adapter)
    monkeypatch.setattr(yahoo.YahooFinanceCrawler, "_finnhub_key_available", lambda _: True)
    result = poll(response(429))
    assert calls == ["AAPL"] and adapter.call_count == 1
    assert "DO_NOT_LOG" not in capsys.readouterr().out + caplog.text
    assert result["last_yahoo"]["fallback_errors"] == 1
    assert result["last_status"] == "failed"
