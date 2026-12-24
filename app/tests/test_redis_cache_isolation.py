"""No external Redis required. Keep cache pressure off durable application state."""

from datetime import date
from unittest.mock import Mock

import pytest
import redis

from app.config import get_settings
from app.core import cache, redis_client
from app.services.news.sentiment.cache import SentimentCache
from app.tests.news.conftest import FakeRedis


@pytest.fixture
def stores(monkeypatch):
    settings = get_settings()
    state_url = "redis://state:6379/0"
    cache_url = "redis://cache:6379/0"
    monkeypatch.setattr(settings, "redis_url", state_url)
    monkeypatch.setattr(settings, "cache_redis_url", cache_url)
    state, results = FakeRedis(), FakeRedis()
    stores = {state_url: state, cache_url: results}
    create = Mock(side_effect=lambda url, **kwargs: stores[url])
    monkeypatch.setattr(redis, "from_url", create)
    redis_client.get_redis_client.cache_clear()
    redis_client._dedicated_cache_client.cache_clear()
    yield state, results, create
    redis_client._dedicated_cache_client.cache_clear()
    redis_client.get_redis_client.cache_clear()


def test_blank_url_reuses_state_client(stores, monkeypatch):
    state, _, create = stores
    monkeypatch.setattr(get_settings(), "cache_redis_url", "")
    assert redis_client.get_cache_redis_client() is redis_client.get_redis_client()
    cache.cache_set("analysis:demo", 15)
    assert state.get("analysis:demo") == "15"
    create.assert_called_once()


def test_only_disposable_results_move(stores):
    state, results, create = stores
    state.set("indicator:old", "legacy")
    redis_client.blacklist_token("revoked", 600)
    with redis_client.redis_lock("etl") as acquired:
        assert acquired
        cache.cache_set("indicator:old", {"price": 3})
        assert cache.cache_get("indicator:old") == {"price": 3}
        cache.cache_invalidate_pattern("indicator:*")
        assert cache.cache_get("indicator:old") is None
        assert state.get("indicator:old") == "legacy"
        cache.cache_set("screen:item", 5)
        cache.cache_delete("screen:item")
        assert not results.store
        assert state.exists("lock:etl")
        assert redis_client.is_token_blacklisted("revoked")
    assert not state.exists("lock:etl")
    assert create.call_count == 2


def test_sentiment_results_separate_from_cost_and_debounce(stores):
    state, results, _ = stores
    sentiment = SentimentCache()
    sentiment.mark_article_failed("failed")
    sentiment.incr_call(date.today(), "test")
    sentiment.set_article("a", {"importance": 2})
    sentiment.set_retail("symbol", 24, {"result": 1})
    assert sentiment.get_article("a") == {"importance": 2}
    assert sentiment.get_retail("symbol", 24) == {"result": 1}
    assert set(results.store) == {sentiment.article_key("a"), sentiment.retail_key("symbol", 24)}
    assert len(state.store) == 2
    results.store.clear()
    assert sentiment.is_article_failed("failed")
    assert sentiment.daily_summary()["total_calls"] == 1


def test_cache_outage_never_redirects_to_state(stores, monkeypatch):
    state, _, create = stores
    state.set("screen:item", "123")
    assert redis_client.get_redis_client() is state
    create.side_effect = redis.ConnectionError("cache down")
    assert cache.cache_get("screen:item") is None
    cache.cache_set("screen:item", 456)
    cache.cache_delete("screen:item")
    cache.cache_invalidate_pattern("screen:*")
    assert state.store == {"screen:item": "123"}
    monkeypatch.setattr(state, "setex", Mock(side_effect=redis.ConnectionError("state down")))
    with pytest.raises(redis.ConnectionError):
        redis_client.blacklist_token("revoked", 60)


def test_configuration_repr_hides_credentials():
    from app.config import AuthSettings, Settings

    marker = "example-only-" * 4
    settings = Settings(
        _env_file=None,
        cache_redis_url=marker,
        redis_url=marker,
        database_url=marker,
        xueqiu_cookie=marker,
        tushare_token=marker,
        deepseek_api_key=marker,
        smtp_password=marker,
    )
    auth = AuthSettings(
        _env_file=None, SECRET_KEY=marker, ADMIN_PASSWORD=marker, DATA_API_KEY=marker
    )
    for config in (settings, auth):
        assert marker not in repr(config)
        assert marker not in str(config)
    assert settings.cache_redis_url == marker
    assert marker == auth.SECRET_KEY
