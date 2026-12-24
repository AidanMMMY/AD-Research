"""Redis caching utilities.

Provides helpers for caching service-layer results with JSON serialization
and TTL. Use the state client directly for locks, counters and business state.
"""

import json
import logging
from collections.abc import Callable
from functools import wraps
from typing import Any, TypeVar

import redis

from app.core.redis_client import get_cache_redis_client

logger = logging.getLogger(__name__)

F = TypeVar("F", bound=Callable[..., Any])

DEFAULT_TTL = 300  # 5 minutes
KEY_PREFIX = "etf"


def _make_key(*parts: Any) -> str:
    """Build a colon-separated cache key."""
    return ":".join([KEY_PREFIX] + [str(p) for p in parts if p is not None])


# Connection, configuration and serialization failures are cache misses. Do not
# log keys, payloads or exception messages (they may contain credentials).
_CACHE_ERRORS = (redis.RedisError, OSError, ValueError, TypeError, OverflowError)


def cache_get(key: str, *, client: redis.Redis | None = None) -> Any | None:
    """Get a JSON-decoded result, returning a miss on cache failure."""
    try:
        if client is None:
            client = get_cache_redis_client()
        value = client.get(key)
        return None if value is None else json.loads(value)
    except _CACHE_ERRORS as exc:
        logger.debug("Cache read skipped (%s)", type(exc).__name__)
        return None


def cache_set(
    key: str, value: Any, ttl: int = DEFAULT_TTL, *, client: redis.Redis | None = None
) -> None:
    """Best-effort JSON write with TTL."""
    try:
        if client is None:
            client = get_cache_redis_client()
        client.setex(key, ttl, json.dumps(value, default=str))
    except _CACHE_ERRORS as exc:
        logger.debug("Cache write skipped (%s)", type(exc).__name__)


def cache_delete(key: str) -> None:
    """Best-effort deletion of a cached result."""
    try:
        get_cache_redis_client().delete(key)
    except _CACHE_ERRORS as exc:
        logger.debug("Cache delete skipped (%s)", type(exc).__name__)


def cache_invalidate_pattern(pattern: str) -> None:
    """Delete matching results. Remaining entries expire by TTL on failure."""
    try:
        client = get_cache_redis_client()
        for key in client.scan_iter(match=pattern):
            client.delete(key)
    except _CACHE_ERRORS as exc:
        logger.debug("Cache invalidation skipped (%s)", type(exc).__name__)


# Legacy names used by scoring and analysis. All cache operations are best-effort.
try_cache_get = cache_get
try_cache_set = cache_set
try_cache_invalidate_pattern = cache_invalidate_pattern


def cached(ttl: int = DEFAULT_TTL, key_func: Callable[..., str] | None = None):
    """Decorator that caches a function's return value in Redis.

    Args:
        ttl: Cache time-to-live in seconds.
        key_func: Optional function that receives the same arguments as the
            wrapped function and returns a cache key string. If omitted, a
            key is built from the function module/name and positional args.
    """

    def decorator(func: F) -> F:
        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            if key_func:
                cache_key = key_func(*args, **kwargs)
            else:
                kw_parts = [
                    f"{k}={v}" for k, v in sorted(kwargs.items()) if v is not None
                ]
                cache_key = _make_key(
                    func.__module__, func.__name__, *args, *kw_parts
                )

            cached_value = cache_get(cache_key)
            if cached_value is not None:
                return cached_value

            result = func(*args, **kwargs)
            cache_set(cache_key, result, ttl=ttl)
            return result

        return wrapper  # type: ignore[return-value]

    return decorator
