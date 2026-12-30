"""Bounded, version-pinned public article text for the existing MiniMax seats."""

import hashlib
import os
import re
from datetime import UTC, datetime
from urllib.parse import urlsplit

from sqlalchemy import func, select

from app.services.news._model_loader import NewsArticle
from app.services.news.content_fetcher import _extraction_is_junk
from app.services.news.world_feeds import LINK_ONLY_SOURCES

MAX_CHARS = 12000
MAX_ARTICLE = 9600
# A directory, a subscription preview and a stored extraction have different rights.
_RESTRICTED = re.compile(
    r"paywall|sign in|log in|register to read|subscribe to|subscriber.only|members only|"
    r"premium content|noarchive|nosnippet|access denied|captcha|付费|会员专享|订阅后|登录后|"
    r"验证码|阅读全文|展开剩余|https?://|www\.|[<>@\x00-\x08\x0b\x0c\x0e-\x1f]|"
    r"(?<!\d)1[3-9]\d{9}(?!\d)|\b(?:sk-|ark-|Bearer )\S{12,}",
    re.I,
)


def _matches(row, ref):
    try:
        stamp = datetime.fromisoformat(ref["date"])
        url = urlsplit(row.url)
    except (TypeError, KeyError, ValueError):
        return False
    text = row.full_content.strip()
    return (
        stamp.tzinfo is not None
        and row.published_at.replace(tzinfo=UTC) == stamp.astimezone(UTC)
        and row.title.strip() == ref["title"]
        and row.source == ref["source"]
        and row.source not in LINK_ONLY_SOURCES
        and row.source not in {"caixin", "seekingalpha"}
        and url.scheme in {"http", "https"}
        and url.hostname
        and not url.username
        and not re.search(r"(^|\.)(seekingalpha\.com|caixin\.com|wsj\.com|ft\.com)$", url.hostname)
        and len(text) >= 240
        and not _RESTRICTED.search(text)
        and not text.endswith(("…", "..."))
        and not _extraction_is_junk(text)
        and text != ref["title"]
        and not (len((row.body or "").strip()) > len(text) and row.body.strip().startswith(text))
    )


def documents(db, sources):
    """One bounded lookup, no downloads, translations, summaries or raw HTML."""
    if os.getenv("FORUM_STORED_TEXT", "1") != "1":
        return {}
    refs = {}
    for src in sources:
        for ref in src["refs"]:
            # Never join two versions of an article across candidate threads.
            if refs.setdefault(ref["id"], ref) != ref:
                refs[ref["id"]] = None
    refs = {k: v for k, v in refs.items() if v is not None}
    if not refs:
        return {}
    a = NewsArticle
    rows = db.execute(
        select(
            a.id,
            a.title,
            a.published_at,
            a.source,
            a.url,
            a.full_content,
            func.substr(a.body, 1, MAX_ARTICLE + 1).label("body"),
        ).where(
            a.id.in_(list(refs)[:100]),
            a.full_content_fetched_at.is_not(None),
            a.ai_cleanup_status == "cleaned",
            a.duplicate_of.is_(None),
            func.length(a.full_content).between(240, MAX_ARTICLE),
        )
    )
    return {r.id: r.full_content.strip() for r in rows if _matches(r, refs[r.id])}


def pin(source, docs):
    """Pin at most two different feeds. They may still be reporting the same event."""
    selected = []
    feeds, seen = set(), set()
    remaining = MAX_CHARS
    for ref in source["refs"]:
        text = docs.get(ref["id"])
        if not text or len(text) > remaining or ref["source"] in feeds:
            continue
        digest = hashlib.sha256(text.encode()).hexdigest()
        if digest in seen:
            continue
        selected.append({"id": ref["id"], "sha256": digest})
        feeds.add(ref["source"])
        seen.add(digest)
        remaining -= len(text)
        if len(selected) == 2:
            break
    return selected


def packet(source, frozen, docs, remaining):
    """Never replace changed material with a new article after opening."""
    hashes = {p["id"]: p["sha256"] for p in frozen or []}
    refs = []
    for ref in source["refs"]:
        text = docs.get(ref["id"])
        if (
            text
            and len(text) <= remaining
            and hashes.get(ref["id"]) == hashlib.sha256(text.encode()).hexdigest()
        ):
            ref = dict(ref, _text=text)
            remaining -= len(text)
        refs.append(ref)
    return dict(source, refs=refs), remaining
