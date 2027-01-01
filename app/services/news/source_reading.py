"""Conservative, source-specific guards for already available publisher material."""

import hashlib
import re
from urllib.parse import urlsplit

from app.services.news._model_loader import NewsArticle

# Same visible boilerplate across 92 unrelated Elecfans threads on 2026-12-31.
# Fingerprint only the exact cleaned template. No user text or fuzzy blocklist.
_ELECFANS_TEMPLATE = "f501f054f49fe05169f48fc75049660f82e5746a154fa0a244baf0e9a7efc288"
_TRANSCRIPT = re.compile(r"\btranscript\b|逐字稿|文字稿", re.I)
_NOTES = re.compile(r"\b(?:sponsors?|show notes|timestamps?)\b|\b\d{1,2}:\d{2}\b", re.I)


def mark_program_notes(row) -> bool:
    """Only for AI feeds. Keep text readable; never promote an episode guide to transcript."""
    if not row.source.startswith(("yt_", "pod_")):
        return False
    try:
        host = urlsplit(row.url).hostname
    except ValueError:
        return False
    if row.source.startswith("yt_"):
        if host not in ("www.youtube.com", "youtube.com"):
            return False
    elif (
        row.engagement.get("feed_text_kind") != "rss_encoded"
        or not _NOTES.search(row.body or "")
        or _TRANSCRIPT.search(row.body or "")
    ):
        # Some publishers do supply real long reads or actual transcripts.
        return False
    row.engagement["feed_only_reason"] = "program_notes"
    return True


def eligible_for_page_fetch():
    """A known unusable page must not displace fresh articles on every drain."""
    from sqlalchemy import func

    return NewsArticle.engagement["feed_only_reason"].as_string().is_(None) & (
        func.coalesce(NewsArticle.engagement["reading_check"]["result"].as_string(), "") != "wire_line"
    )


def rejected_page(article, text: str) -> str | None:
    if article.source == "cn_elecfans_bbs":
        if hashlib.sha256(text.strip().encode()).hexdigest() == _ELECFANS_TEMPLATE:
            return "forum_template"
    if article.source == "digitimes" and article.body:
        candidate = text.strip()
        if candidate.endswith(("...", "…")) and len(candidate) < len(article.body.strip()):
            return "shorter_teaser"
    return None
