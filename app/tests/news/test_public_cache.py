from unittest.mock import Mock


def test_cached_triage_is_scoped_to_public_input_and_model(monkeypatch):
    from types import SimpleNamespace

    from app.core import cache
    from app.services.llm.fallback_provider import FallbackProvider
    from app.services.news.sentiment.sentiment_pipeline import SentimentPipeline

    calls = {}

    def save(key, value, ttl):
        assert ttl == 86400
        assert "sample" not in key
        calls[key] = value

    monkeypatch.setattr(cache, "cache_get", calls.get)
    monkeypatch.setattr(cache, "cache_set", save)
    model = Mock(model="one", is_available=True)
    model.complete.side_effect = ['[{"importance":4}]', "invalid", '[{"importance":5}]']
    redis = Mock()
    redis.get.return_value = None
    provider = FallbackProvider([("sample", model)], redis_client=redis)
    pipeline = object.__new__(SentimentPipeline)
    pipeline.llm = SimpleNamespace(provider=provider)
    for _ in range(2):
        assert "4" in pipeline._public_completion(prompt="sample")
    assert model.complete.call_count == 1
    model.model = "two"
    assert pipeline._public_completion(prompt="sample") == "invalid"
    assert "5" in pipeline._public_completion(prompt="sample")
    assert provider.used_models == {"one", "two"}
