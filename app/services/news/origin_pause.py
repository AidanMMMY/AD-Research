"""Share origin refusal windows between ingest, scheduled and on-demand reads."""

import math
import os
import time
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

from redis.exceptions import RedisError

from app.core.redis_client import get_redis_client

# Concurrent workers must never shorten Retry-After. Store no URL or query.
_EXTEND = """
local ttl = redis.call("PTTL", KEYS[1])
if ttl == -2 or (ttl >= 0 and ttl < tonumber(ARGV[1]) * 1000) then
    redis.call("SET", KEYS[1], "1", "EX", ARGV[1])
end
return 1
"""


def host(url):
    try:
        return (urlsplit(url or "").hostname or "").rstrip(".").removeprefix("www.")
    except ValueError:
        return ""


def enabled():
    default = "0" if os.getenv("APP_ENV", "development") == "development" else "1"
    return os.getenv("NEWS_ORIGIN_PAUSE", default) == "1"


def _key(name):
    return "news:origin:pause:" + name


def paused(names):
    if not enabled():
        return set()
    names = sorted(set(names) - {""})
    if not names:
        return set()
    try:
        values = get_redis_client().mget([_key(name) for name in names])
        return {name for name, value in zip(names, values, strict=True) if value is not None}
    except RedisError:
        # No outbound work when the shared backoff state is unavailable.
        return set(names)


def delay(status, retry):
    floor = {401: 3600, 402: 3600, 403: 3600, 451: 3600, 429: 1800}.get(status, 0)
    if not retry:
        return floor
    try:
        seconds = float(retry)
    except ValueError:
        try:
            seconds = parsedate_to_datetime(retry).timestamp() - time.time()
        except (TypeError, ValueError, OverflowError, OSError):
            return floor
    if not math.isfinite(seconds):
        return floor
    return max(floor, min(2**31 - 1, math.ceil(seconds)))


def record(url, response, *, challenge=False):
    # A confirmed challenge uses the refusal floor. Its HTTP status remains 200.
    status = 403 if challenge else response.status_code
    if status not in (401, 402, 403, 429, 451, 503) or not enabled():
        return False
    name = host(url)
    seconds = delay(status, getattr(response, "headers", {}).get("Retry-After"))
    if not name or not seconds:
        return False
    try:
        get_redis_client().eval(_EXTEND, 1, _key(name), seconds)
    except RedisError:
        pass  # This request and the rest of this batch must still stop.
    return True
