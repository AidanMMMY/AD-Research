"""Redis-based cooldowns shared between discovery and the hourly RSS crawler."""

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest

from app.services.news import discovery, rss_backoff
from app.services.news.sources import global_rss_batch as rss

HOST = "news:discovery:v1:host:example.org"


@pytest.fixture
def cache(_isolated_test_redis):
    if _isolated_test_redis is None:
        pytest.skip("needs isolated Redis")
    return _isolated_test_redis


def test_busy_hosts_back_off_until_quiet(cache):
    for seconds in (3600, 7200, 14400, 21600, 21600):
        cache.delete(HOST)  # Simulate natural expiry between polls.
        rss_backoff.defer(cache, HOST, httpx.Response(429))
        assert seconds - 1 <= cache.ttl(HOST) <= seconds
    assert 43199 <= cache.ttl(HOST + ":429") <= 43200
    cache.delete(HOST, HOST + ":429")
    rss_backoff.defer(cache, HOST, httpx.Response(429))
    assert 3599 <= cache.ttl(HOST) <= 3600


def test_longer_wait_wins_even_when_responses_cross(cache):
    rss_backoff.defer(cache, HOST, httpx.Response(429, headers={"Retry-After": "97200"}))
    rss_backoff.defer(cache, HOST, httpx.Response(403))
    rss_backoff.defer(cache, HOST, httpx.Response(429))
    assert 97198 <= cache.ttl(HOST) <= 97200
    assert int(cache.get(HOST + ":429")) == 2
    other = HOST + ".example"
    deadline = format_datetime(datetime.now(UTC) + timedelta(hours=8), usegmt=True)
    rss_backoff.defer(cache, other, httpx.Response(503, headers={"Retry-After": deadline}))
    assert 28798 <= cache.ttl(other) <= 28801
    assert not cache.exists(other + ":429")


async def test_discovery_and_hourly_share_refusals(cache, monkeypatch):
    feed = ("probe", "test", "https://example.org/feed", "it", "global")
    monkeypatch.setitem(rss.GLOBAL_RSS_BATCHES, "probe", [feed])
    calls = []

    def refuse(req):
        calls.append(req.url.path)
        return httpx.Response(429)

    async with httpx.AsyncClient(transport=httpx.MockTransport(refuse)) as client:
        await discovery.scan(
            0, client=client, state=cache, write=lambda _: 0, feeds=[feed], pause=0
        )
        crawler = rss.GlobalRssBatchCrawler("probe", client=client, state=cache, delay_seconds=0)
        await crawler.fetch_recent()
        assert crawler.outcomes["global_probe"]["status"] == "cooldown"
        cache.delete(HOST)
        await crawler.fetch_recent()
        assert crawler.outcomes["global_probe"]["status"] == "http_429"
        assert 7199 <= cache.ttl(HOST) <= 7200
        assert calls == ["/feed", "/feed"]


def test_denied_scripting_keeps_longer_wait(cache, monkeypatch):
    def denied(*_args):
        raise rss_backoff.ResponseError("disabled")

    monkeypatch.setattr(cache, "eval", denied)
    for seconds in (7200, 3600, 9000):
        rss_backoff.defer(cache, HOST, httpx.Response(429, headers={"Retry-After": str(seconds)}))
        assert max(7200, seconds) - 1 <= cache.ttl(HOST) <= max(7200, seconds)
