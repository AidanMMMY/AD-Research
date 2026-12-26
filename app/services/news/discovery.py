"""Stagger new link-only feeds independently of existing production batches."""

import asyncio
import json
from collections import Counter
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpx

from app.core.redis_client import get_redis_client
from app.services.news.sources.global_rss_batch import _Feed, _world_links
from app.services.news.world_feeds import FIELD_FEEDS, feed_enabled

PREFIX = "news:discovery:v1:"
SLOTS = 6


def cooldown(response):
    default = 86400 if response.status_code in (401, 403, 404, 410, 451) else 3600
    raw = response.headers.get("retry-after", "")
    if raw.isdigit():
        return max(default, int(raw))
    try:
        return max(
            default, int((parsedate_to_datetime(raw) - datetime.now(UTC)).total_seconds()) + 1
        )
    except (ValueError, TypeError, OverflowError):
        return default


def _read_status(raw):
    """A missing or malformed cached observation must not hide the other feeds."""
    if not raw:
        return None
    try:
        status = json.loads(raw)
        if not isinstance(status, dict) or not isinstance(status.get("result"), str):
            return None
        datetime.fromisoformat(status["at"])
        return status
    except (TypeError, ValueError, KeyError):
        return None


def catalog():
    entries = [f for f in FIELD_FEEDS if feed_enabled(f[0])]
    try:
        records = get_redis_client().mget([PREFIX + f[0] for f in entries]) if entries else []
    except Exception:
        records = []
    return [
        {
            "source": "global_" + f[0],
            "label": f[1],
            "language": f[3],
            "desk": f[5],
            "last": _read_status(records[i]) if i < len(records) else None,
        }
        for i, f in enumerate(entries)
    ]


async def scan(slot, *, client, state, write, feeds=FIELD_FEEDS, pause=1):
    """One public GET per eligible feed per hour. Persist only verified link metadata."""
    attempted = written = errors = 0
    for row in feeds[slot::SLOTS]:
        feed = _Feed(*row[:5])
        key = PREFIX + feed.slug
        host = PREFIX + "host:" + urlsplit(feed.url).hostname
        if (
            not feed_enabled(feed.slug)
            or state.exists(host)
            or not state.set(key + ":lease", "1", ex=3300, nx=True)
        ):
            continue
        if attempted:
            await asyncio.sleep(pause)
        attempted += 1
        status = {"at": datetime.now(UTC).isoformat(), "found": 0, "written": 0}
        counts = Counter()
        try:
            async with asyncio.timeout(12):
                articles = await _world_links(client, feed, 3, diagnostics=counts)
            status["found"] = len(articles)
            if counts["invalid_xml"] or counts["unsupported_feed"]:
                status["result"] = "invalid_xml" if counts["invalid_xml"] else "unsupported_feed"
                errors += 1
            elif articles:
                status["written"] = write(articles)
                status["latest"] = articles[0].published_at.isoformat()
                written += status["written"]
                status["result"] = "saved" if status["written"] else "no_insert"
            else:
                status["result"] = "no_recent_match"
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            status["result"] = f"http_{code}"
            errors += 1
            if code in (401, 403, 404, 410, 429, 451, 503) or exc.response.headers.get(
                "retry-after"
            ):
                state.set(host, "1", ex=cooldown(exc.response))
        except Exception as exc:
            errors += 1
            status["result"] = "oversized" if counts["oversized"] else type(exc).__name__
        if counts:
            status["diagnostics"] = dict(counts)
        state.set(key, json.dumps(status), ex=7 * 86400)
    return {
        "attempted": attempted,
        "written": written,
        "errors": errors,
        **({"partial_reason": "feed_errors"} if errors else {}),
    }


async def run_slot(write):
    async with httpx.AsyncClient() as client:
        return await scan(
            datetime.now(UTC).minute // 10, client=client, state=get_redis_client(), write=write
        )
