"""Safe, bounded poll diagnostics shared by the 14 AI source groups."""

import asyncio
import logging
import re
from collections import Counter
from datetime import UTC, datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx

from app.services.news.normalizer import _FUTURE_TOLERANCE
from app.services.news.rss_backoff import defer
from app.services.news.source_reading import mark_program_notes
from app.services.news.sources.edu_batch import _youtube_descriptions_to_summary
from app.services.news.sources.rss_common import parse_rss_items

logger = logging.getLogger(__name__)


async def poll_feeds(crawler, client, decode):
    articles = []
    state = crawler.state
    crawler.outcomes = {}
    for feed in crawler.feeds:
        source = feed.slug
        result = crawler.outcomes[source] = {"status": "empty", "candidates": 0}
        host_key = "news:discovery:v1:host:" + urlsplit(feed.url).hostname
        feed_key = "news:rss:defer:" + source
        counts = Counter()
        try:
            if state is not None and state.exists(host_key, feed_key):
                result["status"] = "cooldown"
                continue
            response = await client.get(feed.url)
            response.raise_for_status()
            xml = decode(response)
            if source.startswith("yt_") and feed.url.startswith("https://www.youtube.com/feeds/"):
                xml = _youtube_descriptions_to_summary(xml)
            rows = parse_rss_items(
                xml,
                # Only Yesky has a checked Chinese local clock. An explicit RSS
                # offset still wins, and an absent date remains inadmissible.
                default_tz=timezone(timedelta(hours=8)) if source == "cn_yesky_news" else UTC,
                source=source,
                market=feed.market,
                language=feed.language,
                default_author=feed.display_name,
                max_items=crawler._max_items,
                require_publication_time=True,
                diagnostics=counts,
            )
            # Preserve the publisher clock. An undated item must never look new
            # on every poll. A scheduled post can be reconsidered when due.
            limit = datetime.now(UTC) + _FUTURE_TOLERANCE
            dated = [row for row in rows if row.published_at <= limit]
            if len(dated) != len(rows):
                counts["future"] += len(rows) - len(dated)
            if source in {"cn_people_it", "cn_people_energy", "cn_people_scitech"}:
                dated = _current_people_items(dated, limit - _FUTURE_TOLERANCE, counts)
            rows = dated
            for row in rows:
                # Keep the source-native ID (including //) for idempotent replay.
                if source == "cn_yesky_news" and re.fullmatch(
                    r"//news[.]yesky[.]com/[a-zA-Z0-9_/-]+[.]shtml", row.url
                ):
                    row.url = "https:" + row.url
                    counts["resolved_relative_url"] += 1
                if mark_program_notes(row):
                    counts["program_notes" if row.body else "program_link"] += 1
            if rows:
                result.update(status="candidates", candidates=len(rows))
                articles.extend(rows)
            elif counts["invalid_xml"]:
                result["status"] = "invalid_xml"
            elif counts["unsupported_feed"]:
                result["status"] = "unsupported_feed"
            elif counts["undated"] or counts["future"]:
                result["status"] = "unverified_time"
            elif counts["sampled"]:
                result["status"] = "no_match"
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            result["status"] = f"http_{code}"
            if state is not None and (
                code in (401, 403, 404, 410, 429, 451, 503) or "retry-after" in exc.response.headers
            ):
                try:
                    defer(state, feed_key if code in (404, 410) else host_key, exc.response)
                except Exception:
                    result["cooldown_error"] = True
        except (TimeoutError, httpx.TimeoutException):
            result["status"] = "timeout"
        except Exception as exc:
            result["status"] = "error"
            logger.warning("AI feed %s failed (%s)", source, type(exc).__name__)
        if counts:
            result["diagnostics"] = dict(counts)
        if crawler._delay > 0:
            await asyncio.sleep(crawler._delay)
    return articles


def _current_people_items(rows, now, counts):
    """Legacy endpoints may reissue a 2014 URL with a 2024 timestamp."""
    accepted = []
    for row in rows:
        day = re.search(r"/(?:n|n1|n2)/([0-9]{4})/([0-9]{4})/", row.url)
        if day and "".join(day.groups()) != row.published_at.astimezone(timezone(timedelta(hours=8))).strftime("%Y%m%d"):
            counts["date_conflict"] += 1
        elif not now - timedelta(days=7) <= row.published_at <= now:
            counts["outside_week"] += 1
        else:
            accepted.append(row)
    return accepted
