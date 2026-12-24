"""Shared admission control for disclosure traffic. Never retry access denials."""

import logging
import os
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import requests
from redis.exceptions import RedisError

from app.core.redis_client import get_redis_client, redis_lock

log = logging.getLogger(__name__)
PREFIX = "filings:v1:"
MAX_BYTES = 32 * 1024 * 1024


class SourceError(requests.RequestException):
    pass


class Paused(SourceError):
    pass


def retry_delay(value):
    try:
        return max(30, int(value))
    except (ValueError, TypeError):
        try:
            return max(
                30, int((parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()) + 1
            )
        except (TypeError, ValueError, OverflowError):
            return 1800


def check_response(client, source, response):
    key = PREFIX + source + ":pause"
    status = response.status_code
    if status == 429:
        delay = retry_delay(response.headers.get("Retry-After"))
        client.set(key, "429", ex=delay)
        log.warning("filings %s HTTP 429, paused %ds", source, delay)
        raise Paused(f"{source} HTTP 429")
    if status in (401, 403, 451):
        client.set(key, str(status))
        log.error("filings %s HTTP %s; paused until reviewed", source, status)
        raise Paused(f"{source} HTTP {status}")
    if status != 200:
        raise SourceError(f"{source} HTTP {status}")


def fetch(source, method, url, *, limit=MAX_BYTES, **kwargs):
    """Buffer a bounded body while holding the lease, including streaming downloads."""
    if source == "cninfo" and os.getenv("CNINFO_PAUSED", "").lower() in ("1", "true"):
        raise Paused("cninfo paused after HTTP 403")
    key = PREFIX + source
    try:
        client = get_redis_client()
        for attempt in range(2):
            with redis_lock(key, expire_seconds=110, wait_timeout=12) as held:
                if not held:
                    raise Paused(f"{source} busy")
                pause = client.get(key + ":pause")
                if pause:
                    raise Paused(f"{source} paused ({pause})")
                delay = client.pttl(key + ":gap")
                if delay > 0:
                    time.sleep(delay / 1000)
                started = time.monotonic()
                try:
                    with method(url, allow_redirects=False, stream=True, **kwargs) as r:
                        if (
                            r.status_code in (500, 502, 503, 504)
                            and not attempt
                            and not r.headers.get("Retry-After")
                        ):
                            continue
                        if r.status_code == 503 and r.headers.get("Retry-After"):
                            client.set(
                                key + ":pause", "503", ex=retry_delay(r.headers.get("Retry-After"))
                            )
                        check_response(client, source, r)
                        buf = bytearray()
                        for chunk in r.iter_content(65536):
                            if time.monotonic() - started > 60 or len(buf) + len(chunk) > limit:
                                raise SourceError(f"{source} exceeded response limits")
                            buf.extend(chunk)
                        if any(
                            t in bytes(buf[:8192]).lower()
                            for t in (
                                b"acw_sc__v2",
                                b"captcha",
                                b"access denied",
                                b"verify you are human",
                            )
                        ):
                            client.set(key + ":pause", "challenge")
                            log.error("filings %s challenge; paused until reviewed", source)
                            raise Paused(f"{source} challenge")
                        r._content = bytes(buf)
                        r._content_consumed = True
                        return r
                except (requests.Timeout, requests.ConnectionError):
                    if attempt:
                        raise SourceError(f"{source} connection failed") from None
                finally:
                    client.set(key + ":gap", 1, ex=5)
    except RedisError as exc:
        raise Paused("filing limits unavailable") from exc
    raise SourceError(f"{source} request failed")


def cninfo_request(method, url, **kwargs):
    # Existing offline import tools may run without a platform Redis instance.
    if os.getenv("DISCLOSURE_GUARDS") != "1":
        kwargs.setdefault("allow_redirects", False)
        return method(url, **kwargs)
    kwargs.pop("stream", None)
    kwargs.pop("allow_redirects", None)
    return fetch("cninfo", method, url, **kwargs)
