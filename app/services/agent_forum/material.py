"""Bounded, version-pinned public article text for the existing MiniMax seats."""

import hashlib
import os
import re
from collections import defaultdict, deque
from datetime import UTC, datetime
from urllib.parse import urlsplit

from sqlalchemy import func, select

from app.services.news import acceptance
from app.services.news._model_loader import NewsArticle
from app.services.news.content_fetcher import _extraction_is_junk
from app.services.news.reading_evidence import reason
from app.services.news.world_feeds import LINK_ONLY_SOURCES

MAX_CHARS = 12000
MAX_ARTICLE = 9600
# A directory, a subscription preview and a stored extraction have different rights.
_RESTRICTED = re.compile(
    r"paywall|sign in|log in|register to read|subscribe to|subscriber.only|members only|"
    r"premium content|noarchive|nosnippet|access denied|captcha|付费(?!用户(?!专享|可见|可读|阅读|才能)|人数|率|转化|订户|客户|规模|账户)|会员专享|订阅后|登录后|"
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
        and not acceptance.invalid_text(text)
        and len(text) >= 240
        and not _RESTRICTED.search(text)
        and not text.endswith(("…", "..."))
        and not _extraction_is_junk(text)
        and text != ref["title"]
        and not (len((row.body or "").strip()) > len(text) and row.body.strip().startswith(text))
    )


def _fair_refs(sources, limit=256):
    """Check conflicts globally, then rotate across categories and topics at each depth."""
    refs = {}
    groups = defaultdict(deque)
    for src in sources:
        group = groups[src.get("category")]
        for ref in src["refs"]:
            if refs.setdefault(ref["id"], ref) != ref:
                refs[ref["id"]] = None
        if src["refs"]:
            group.append(deque(src["refs"]))
    queue = deque(group for group in groups.values() if group)
    selected = {}
    while queue and len(selected) < limit:
        group = queue.popleft()
        topic = group.popleft()
        key = topic.popleft()["id"]
        if refs[key] is not None:
            selected[key] = refs[key]
        if topic:
            group.append(topic)
        if group:
            queue.append(group)
    return selected


def documents(db, sources, *, reasons=None):
    """One bounded lookup, no downloads, translations, summaries or raw HTML."""
    if os.getenv("FORUM_STORED_TEXT", "1") != "1":
        return {}
    refs = _fair_refs(sources)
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
            a.full_content_fetched_at,
            a.ai_cleanup_status,
            a.engagement,
            a.duplicate_of,
            func.substr(a.body, 1, MAX_ARTICLE + 1).label("body"),
        ).where(
            a.id.in_(list(refs)),
            func.length(a.full_content).between(1, MAX_ARTICLE),
        )
    )
    result = {}
    for r in rows:
        code = reason(r) or acceptance.classify(r)
        if code in ("page", "source_text"):
            if _matches(r, refs[r.id]):
                result[r.id] = r.full_content.strip()
            else:
                code = "unverified"
        if reasons is not None:
            reasons[r.id] = code
    return result


def pin(source, docs):
    """Pin at most two different feeds. They may still be reporting the same event."""
    selected = []
    feeds, seen = set(), set()
    remaining = MAX_CHARS
    for ref in source["refs"]:
        text = docs.get(ref["id"])
        if not text or len(text) > remaining or not topical(source, text):
            continue
        origin = (
            "cls"
            if re.search(
                r"财联社记者获悉|文章来源[：:]\s*财联社|本文来自微信公众号[：:]\s*财联社", text
            )
            else ref["source"]
        )
        if origin in feeds:
            continue
        digest = hashlib.sha256(text.encode()).hexdigest()
        if digest in seen:
            continue
        selected.append({"id": ref["id"], "sha256": digest})
        feeds.add(origin)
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


def required():
    return os.getenv("FORUM_REQUIRE_BODY") == "1"


def topical(source, text):
    """A topic match is only a lead. Never infer that a metric was actually disclosed."""
    if source.get("category") != "专题":
        return True
    from app.services.digest.specialists import DOMAINS, PATTERNS

    for key, (label, *_rest) in DOMAINS.items():
        if label == source["label"]:
            if key == "space":
                return bool(
                    re.search(
                        r"在轨(?:率|运行|卫星|故障)|卫星(?:互联网|通信|宽带)(?:服务|用户|收入|运营|订阅)|"
                        r"(?:星链|卫星|Starlink).{0,36}(?:付费用户|月活|续费|带宽|订阅|停服|断网|客户|subscribers?|outage)|"
                        r"(?:付费用户|订阅收入|续费率).{0,36}(?:星链|卫星)|"
                        r"(?:satellite (?:internet|broadband)|Starlink).{0,45}(?:revenue|customers|service|subscribers)",
                        text,
                        re.I,
                    )
                )
            return bool(PATTERNS[key].search(text))
    return True


def screened(db, options):
    if not required():
        return options
    docs = documents(db, list(options.values()))
    results = {}
    for key, src in options.items():
        ids = {x["id"] for x in pin(src, docs)}
        if ids:
            results[key] = dict(src, refs=[r for r in src["refs"] if r["id"] in ids])
    return results


def current(source, frozen, docs):
    if not frozen:
        return False
    # An older thread may include extra unpinned titles. Never quietly change
    # the indices used by earlier posts, or attach a new version as evidence.
    pinned = {p["id"]: p["sha256"] for p in frozen}
    return bool(pinned) and all(
        ref["id"] in pinned
        and ref["id"] in docs
        and topical(source, docs[ref["id"]])
        and hashlib.sha256(docs[ref["id"]].encode()).hexdigest() == pinned[ref["id"]]
        for ref in source["refs"]
    )


def annotated(db, source, frozen):
    if not frozen:
        return source
    reasons = {}
    docs = documents(db, [source], reasons=reasons)
    old = {p["id"]: p["sha256"] for p in frozen or []}
    refs = []
    for ref in source["refs"]:
        key = ref["id"]
        code = reasons.get(key, "unverified")
        if key in docs and not topical(source, docs[key]):
            code = "off_topic"
        if (
            key in old
            and key in docs
            and hashlib.sha256(docs[key].encode()).hexdigest() != old[key]
        ):
            code = "changed"
        refs.append(dict(ref, quality=code, pinned=key in old))
    return dict(source, refs=refs)
