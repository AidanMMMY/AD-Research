"""A rejected batch must not immediately monopolize the next translation slot."""

import json
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from sqlalchemy.orm import sessionmaker

from app.services.news import batch_translation as bt


@pytest.mark.parametrize(
    ("validation_error", "store_down"), [(True, False), (False, False), (True, True)]
)
def test_defers_only_submitted_rows_after_upstream_422(
    db_session, monkeypatch, _isolated_test_redis, validation_error, store_down
):
    cache = _isolated_test_redis
    if cache is None:
        pytest.skip("needs isolated Redis")
    now = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)
    for i in range(1, 21):
        db_session.add(
            bt.N(
                id=i,
                title="Order",
                language="en",
                source="wire",
                source_id=str(i),
                url_hash=str(i),
                url="https://example.org",
                published_at=now,
                fetched_at=now,
            )
        )
    db_session.commit()
    monkeypatch.setattr(bt, "SessionLocal", sessionmaker(bind=db_session.get_bind()))
    monkeypatch.setattr(bt, "enabled", lambda: True)
    monkeypatch.setattr(bt, "redis_lock", lambda *a, **kw: nullcontext(True))
    monkeypatch.setattr(bt, "get_redis_client", lambda: cache)
    monkeypatch.setattr(bt.trial, "request_kind", lambda: "news_translate")
    monkeypatch.setattr(bt.trial, "preflight_blocked", lambda: False)
    monkeypatch.setattr(bt.trial, "record_output", Mock())
    cls = bt.trial.BatchRejected if validation_error else bt.trial.TrialPaused
    provider = Mock()
    provider.complete.side_effect = cls("unavailable")
    monkeypatch.setattr(bt, "MiniMaxProvider", lambda **kw: provider)
    if store_down:
        monkeypatch.setattr(cache, "pipeline", Mock(side_effect=bt.RedisError()))
    with pytest.raises(cls):
        bt.run_batch()
    assert provider.complete.call_count == 1
    bt.trial.record_output.assert_not_called()
    # The scheduler rotates oldest/newest priority with the clock.
    submitted = set(json.loads(provider.complete.call_args.args[0]))
    remaining = {f"t{i}" for i in range(1, 21)} - submitted
    assert len(submitted) == 16 and len(remaining) == 4
    for i in range(1, 21):
        ttl = cache.ttl(bt.PREFIX + str(i))
        if validation_error and not store_down and f"t{i}" in submitted:
            assert 898 <= ttl <= 900
        else:
            assert ttl == -2
        assert db_session.get(bt.N, i).title_zh is None
    if validation_error and not store_down:
        provider.complete.side_effect = None
        provider.complete.return_value = json.dumps({min(remaining): "订单"})
        result = bt.run_batch()
        assert set(json.loads(provider.complete.call_args.args[0])) == remaining
        assert result["written"] == 1 and result["fetched"] == 4
