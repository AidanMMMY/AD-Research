"""Fetch full article body with a tiered extraction pipeline.

The fetcher turns a ``news_article.url`` into a clean, boilerplate-free
body stored in ``news_article.full_content`` so the detail page renders
immediately. Extraction tiers, in order:

1. **Local trafilatura** — download the page with httpx and extract the
   main content locally. Free, fast, no external rate limit, and
   purpose-built for stripping navigation/ads/related-links.
2. **Jina Reader** (``r.jina.ai``) — external fallback when the local
   extraction finds nothing (JS-heavy pages, anti-bot HTML).
3. **LLM-from-HTML** — when both deterministic tiers fail (in
   particular when the Jina circuit breaker is open, e.g. balance
   exhausted), hand the stripped page text to the configured LLM
   provider and ask for the article body only. Only fires on a *real*
   page (direct download returned an actual article page, not an
   anti-bot captcha shell); controlled by
   ``settings.news_content_llm_fallback`` and the env switch
   ``LLM_EXTRACT_ENABLED`` (default on, ``0``/``false`` disables).

Flow
----
1. Check ``news_article.full_content`` + ``full_content_fetched_at``.
   If the cache is fresh (< 24h) return it as-is.
2. Run the tiers above until one yields a body, then clean the result
   deterministically (strip repeated titles / metadata / navigation
   noise) and store it back to the DB.
3. On any failure at every tier, log it and return ``None`` — the
   caller then falls back to the original ``body`` (the RSS summary
   already available).

The 24-hour TTL is enforced by the caller; the fetcher itself just
re-fetches whenever invoked. That keeps the service unit-testable and
avoids time-of-day decisions inside the module.
"""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

import httpx
from sqlalchemy.orm import Session

from app.config import get_settings
from app.services.news import origin_pause, publisher_sections
from app.services.news._model_loader import NewsArticle
from app.services.news.acceptance import invalid_text, page_signals, preview, ranking_start, stamp
from app.services.news.public_paragraphs import explicit_access_limit, visible_paragraphs
from app.services.news.source_reading import rejected_page
from app.services.news.world_feeds import LINK_ONLY_SOURCES
from app.services.news.zh_convert import convert_article_text_fields

logger = logging.getLogger(__name__)

# Public Jina Reader endpoint. Free for personal use, no API key.
JINA_READER_URL: Final[str] = "https://r.jina.ai"

# 30-second timeout per request — Jina can be slow on large pages.
REQUEST_TIMEOUT: Final[float] = 30.0

# Direct HTML download (tier 1) uses a shorter timeout — origin servers
# are usually fast, and a slow one just means we fall through to Jina.
HTML_REQUEST_TIMEOUT: Final[float] = 20.0

# Browser-like UA for direct page downloads; several CN finance sites
# 403 generic HTTP-client agents.
_HTML_USER_AGENT: Final[str] = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0.0.0 Safari/537.36"
)

# Cap on the stripped page text handed to the LLM fallback tier
# (~12k 字符 ≈ 3-6k tokens，保留头部，超长截尾，控制 token 成本).
_LLM_MAX_INPUT_CHARS: Final[int] = 12_000

# LLM 输出低于这个长度一律判负：真正文几乎不可能不足 200 字，
# 短输出基本是拒答/摘要/截断幻觉。
_LLM_MIN_OUTPUT_CHARS: Final[int] = 200

# The LLM fallback must return at least this fraction of its input
# (before cleaning) — a much shorter answer usually means the model
# summarised instead of extracting.
_LLM_MIN_OUTPUT_RATIO: Final[float] = 0.15

# Minimum meaningful body length after deterministic cleanup. If the
# cleaned body is shorter than this, we fall back to the raw Jina
# Markdown so the user still has something to read.
# 20 was too strict (review-news-analyst P0-5): short news flashes and
# Jina's truncated excerpts were rejected, showing a red `failed` Alert
# on every detail page. 80 chars roughly maps to "one meaningful sentence".
MIN_BODY_LENGTH: Final[int] = 80

# Hard cap on stored content to keep the DB row reasonable.
MAX_CONTENT_CHARS: Final[int] = 10_000

# Cache TTL applied by callers when deciding whether to re-fetch.
CACHE_TTL: Final[timedelta] = timedelta(hours=24)

# Retry budget for the full-content drain (2026-08-17), mirroring
# ``translation_service._MAX_TRANSLATION_ATTEMPTS``. A row whose fetch
# keeps failing (anti-bot page, dead URL, Jina outage) increments
# ``fulltext_attempts`` on every failed ``fetch``; once it reaches this
# cap the 10-minute drain stops selecting it, so a handful of poison
# rows can no longer occupy the newest-first batch window forever and
# starve the real backlog. The daily ``news_attempts_daily_reset`` job
# zeroes capped rows so a transient outage window self-heals.
_MAX_FULLTEXT_ATTEMPTS: Final[int] = 5

# ---------------------------------------------------------------------------
# Flattened-body detection (2026-08-01, huxiu 段落粘连)
# ---------------------------------------------------------------------------

# A stored body at least this long that contains not a single newline is
# a flattened RSS dump: the ingest path stripped every block-level tag
# (</p>, <br>, </div>, …) down to a space, so the paragraph structure of
# the original article is lost (虎嗅 huxiu 全文 RSS 是典型案例，正文
# 全部粘成一段）。Such a cache entry must not be treated as "done" —
# re-extracting from the article page (trafilatura) recovers the real
# ``\n\n`` paragraph structure the detail page renders.
_FLATTENED_MIN_CHARS: Final[int] = 400


def _looks_flattened(text: str | None) -> bool:
    """Return True when a stored body lost its paragraph structure.

    合法的短快讯（< 400 字）不受影响；真正的长文几乎不可能连一个
    换行都没有，因此"长文 + 零换行"基本可以断定是 HTML 块级标签被
    打平成空格的产物。
    """
    return bool(text) and len(text) >= _FLATTENED_MIN_CHARS and "\n" not in text


# ---------------------------------------------------------------------------
# Jina Reader circuit breaker (2026-08-01, Jina 余额耗尽故障)
# ---------------------------------------------------------------------------

# Jina answers 402 when the paid balance is exhausted and 429 when the
# account is rate-limited. Without a breaker, the 10-minute full-content
# drain keeps calling Jina for every backlog row even though each call
# is guaranteed to fail until a human recharges the account (402) or the
# rate window resets (429). The breaker trips on those statuses and
# short-circuits subsequent calls for a cooldown, so the drain fails
# fast and the log line tells ops exactly what to do.
_JINA_BREAKER_COOLDOWN_SEC: Final[dict[int, float]] = {
    402: 3600.0,  # 余额耗尽只能人工充值，冷却 1 小时再探
    429: 300.0,  # 速率限制几分钟内自愈
    403: 600.0,  # AbuseAlleviation / 域名封锁，冷却 10 分钟
}

# Module-level breaker state (monotonic deadline + human-readable
# reason). Per-process by design: the drain and the API workers each
# keep their own, and a restart resets it — a recharged account starts
# working again at the latest on the next deploy / cooldown expiry.
_jina_breaker_until: float = 0.0
_jina_breaker_reason: str = ""


def _jina_breaker_open() -> str | None:
    """Return the breaker reason while the breaker is open, else None."""
    if _jina_breaker_reason and time.monotonic() < _jina_breaker_until:
        return _jina_breaker_reason
    return None


def _trip_jina_breaker(status_code: int, body: str) -> str:
    """Open the Jina breaker for ``status_code``; return the reason."""
    global _jina_breaker_until, _jina_breaker_reason
    cooldown = _JINA_BREAKER_COOLDOWN_SEC.get(status_code, 300.0)
    _jina_breaker_until = time.monotonic() + cooldown
    if status_code == 402:
        # 生产实例 2026-07-30 起全量 402（InsufficientBalanceError）：
        # investing/marketwatch/ft 等依赖 Jina 的源整体失败，需充值。
        _jina_breaker_reason = (
            "jina balance exhausted (http 402) — recharge the Jina "
            "account; skipping Jina calls for "
            f"{int(cooldown)}s"
        )
    elif status_code == 429:
        _jina_breaker_reason = (
            f"jina rate-limited (http 429); backing off for {int(cooldown)}s"
        )
    else:
        snippet = (body or "")[:120].strip()
        _jina_breaker_reason = (
            f"jina returned http {status_code} ({snippet}); "
            f"backing off for {int(cooldown)}s"
        )
    logger.warning("ContentFetcher: %s", _jina_breaker_reason)
    return _jina_breaker_reason


def _reset_jina_breaker() -> None:
    """Reset the breaker — exposed for tests."""
    global _jina_breaker_until, _jina_breaker_reason
    _jina_breaker_until = 0.0
    _jina_breaker_reason = ""

# ---------------------------------------------------------------------------
# Deterministic Jina-body cleaners
# ---------------------------------------------------------------------------

# Structured plain-text response from Jina separates headers from the
# actual Markdown body. Example:
#   Title: ...
#   URL Source: ...
#   Published Time: ...
#   Markdown Content:
#   # ...
_MARKDOWN_SECTION_RE: Final[re.Pattern[str]] = re.compile(
    r"^Markdown Content:\s*\n(.*)",
    re.DOTALL | re.MULTILINE,
)

# Date / source / author metadata that Jina often leaves at the top of
# the Markdown body after the title.
_METADATA_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\s*"
    r"(\d{4}[\-/年]\d{1,2}[\-/月]\d{1,2}[日]?\s*(\d{1,2}:\d{2})?)"
    r"|(.*\d{4}[\-/年]\d{1,2}[\-/月]\d{1,2}[日]?.*)"
    r"|(发表于.*)"
    r"|(来源[：:].*)"
    r"|(作者[：:].*)"
    r"|(编辑[：:].*)"
    r"|(阅读[：:]\s*\d+)"
    r"|(.*\d+次浏览)"
    r"|(.*记者.*)"
    r"|(.*日报.*)"
    r"\s*)$",
    re.IGNORECASE,
)

# Navigation / footer / boilerplate lines that are not article body.
_BOILERPLATE_RE: Final[re.Pattern[str]] = re.compile(
    r"^("
    r"更多阅读|相关阅读|推荐阅读|延伸阅读|相关文章|热门文章|热门推荐"
    r"|返回首页|返回列表|返回顶部|上一篇|下一篇|文章分类"
    r"|分享到[:：]?.*|收藏|打印|字号|相关稿件|我要纠错|扫一扫"
    r"|免责声明|版权所有|备案|京ICP备|京公网安备|网站标识码"
    r"|原文链接|查看原文|点击阅读|阅读全文|展开全文"
    r"|责任编辑[:：]?.*|值班编辑[:：]?.*|审核[:：]?.*"
    r"|VIP课程推荐|APP专享.*|收起"
    r"|https?://\S+"
    r")$",
    re.IGNORECASE,
)

# Short promo / call-to-action lines (follow-us, QR-code, fan perks).
# Only matched on standalone short lines so a legitimate in-body
# sentence mentioning 扫码 is not nuked.
_PROMO_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"扫描二维码|扫码关注|粉丝福利|关注公众号|关注我们|微信扫码|"
    r"扫码下载|下载客户端|打开APP|打开App"
)
_PROMO_LINE_MAX_LEN: Final[int] = 60

# English boilerplate lines commonly left behind by Jina Reader on
# ad-heavy sites (NDTV Profit, jiemian EN, Yahoo syndication, ...).
# ``fullmatch`` against the de-marked probe only — anchored so a legit
# in-body sentence ("Advertisement revenue grew 20%") survives.
_EN_BOILERPLATE_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"("
    r"advertisements?"
    r"|scan to download( the app)?"
    r"|get (the )?app"
    r"|get it on google play"
    r"|download on the app store"
    r"|read time\s*:.*"
    r"|published on.*"
    r"|last updated on.*"
    r"|listen to this article.*"
    r"|sign up( for.*)?"
    r"|subscribe( to.*)?"
    r"|follow us.*"
    r"|share this( article)?.*"
    r"|copy (the )?link.*"
    r"|click here.*"
    r"|trending( now)?"
    r"|most (popular|read|viewed)"
    r"|related (stories|articles|news)"
    r"|recommended( for you)?"
    r"|also read:?.*"
    r"|more from .*"
    r"|download the app.*"
    r"|for a clutter-free.*"
    r"|author\s*:.*"
    r"|\(?(photo|image) (source|credit)[^)]*\)?"
    # "Jul 29, 2026 09:47 IST" — a bare English date (+ optional time /
    # timezone) with no prose around it is a metadata line, not body.
    r"|[A-Z][a-z]{2}\.? \d{1,2}, \d{4}( \d{1,2}:\d{2}(:\d{2})? ?[A-Z]{2,4})?"
    r")",
    re.IGNORECASE,
)
_EN_BOILERPLATE_MAX_LEN: Final[int] = 120

# Markdown link atoms used to detect link-only navigation lines:
#   [text](url)                        plain link (text may be empty)
#   ![alt](img)                        image
#   [![alt](img)](url)                 linked image
#   [Headline ![alt](img)](url)        related-story card (thumbnail
#                                      embedded in the link text)
# The URL group tolerates one level of nested parens so javascript
# hrefs like ``(javascript:void(0))`` still count as links.
_MD_IMG_ALT: Final[str] = r"!\[[^\]]*\]\((?:[^)(]|\([^)]*\))*\)"
_MD_IMG_LINK_RE: Final[re.Pattern[str]] = re.compile(
    r"\[" + _MD_IMG_ALT + r"\]\((?:[^)(]|\([^)]*\))*\)"
)
_MD_LINK_ATOM_RE: Final[re.Pattern[str]] = re.compile(
    r"!?\[(?:[^\[\]]|" + _MD_IMG_ALT + r")*\]\((?:[^)(]|\([^)]*\))*\)"
)
# What may remain on a line once every link atom is removed for the
# line to still count as "nothing but links": bullets, heading marks
# and separators. (``*   #### [Headline](url)`` — a related-stories
# heading — is as much navigation as ``* [Headline](url)``.)
_LINK_ONLY_RESIDUE_CHARS: Final[str] = " \t-*•|>—/·~+#_"

# Some DeepSeek-style models leak reasoning blocks wrapped in <think>.
_THINK_TAG_RE: Final[re.Pattern[str]] = re.compile(r"<think>.*?</think>", re.DOTALL)


def _strip_think_tags(text: str) -> str:
    """Remove any ``<think>...</think>`` reasoning blocks from LLM output."""
    return _THINK_TAG_RE.sub("", text)


def _extract_markdown_section(raw: str) -> str:
    """Return the ``Markdown Content:`` section from Jina's plain-text response.

    If the response is already plain Markdown (no headers), return it as-is.
    """
    raw = raw.replace("\r\n", "\n")
    m = _MARKDOWN_SECTION_RE.search(raw)
    if m:
        return m.group(1).strip()
    return raw.strip()


def _is_lead_sentence(line: str) -> bool:
    # Korean and English reporting often has a sentence-final ASCII period
    # after an ISO date. Do not rescue bare dates, abbreviated bylines or URLs.
    if len(line) < _FLASH_MIN_CHARS:
        return False
    if re.search(r"[。！？]", line):
        return True
    return (
        len(line) >= MIN_BODY_LENGTH
        and bool(re.search(r"""[.!?]["'’”)]?$""", line))
        and not re.search(r"https?://|@|^#+|^(?:updated|published|author)\s*:", line, re.I)
        and sum(c.isalpha() for c in line) >= 40
    )


def _strip_leading_title_and_metadata(text: str, title: str) -> str:
    """Remove the repeated title, date, source and author lines at the top.

    Stops as soon as it encounters a non-metadata line so that real short
    headings inside the body are preserved.
    """
    if not text:
        return text

    lines = text.splitlines()
    title_norm = _normalize_text(title)
    start = 0

    for i, raw in enumerate(lines):
        stripped = raw.strip()
        if not stripped:
            start = i + 1
            continue

        # Heading that matches the article title.
        heading = re.sub(r"^#+\s*", "", stripped).strip()
        if _normalize_text(heading) == title_norm:
            start = i + 1
            continue

        # A dateline/byline can be part of the first (or only) paragraph.
        # The old pattern also matched entire news stories containing 记者,
        # 日报 or an ISO date anywhere. Keep sentences, not bare bylines.
        if _METADATA_RE.match(stripped) and not _is_lead_sentence(stripped):
            start = i + 1
            continue

        # Standalone URL right under the title is also header noise.
        if stripped.startswith(("http://", "https://")):
            start = i + 1
            continue

        # Looks like a real paragraph / heading — stop stripping.
        break

    return "\n".join(lines[start:])


def _remove_duplicate_title(text: str, title: str) -> str:
    """Remove any later standalone occurrence of the article title."""
    if not title or not text:
        return text

    escaped = re.escape(title)
    # Match title as a plain line or as a markdown heading.
    pattern = re.compile(r"^\s*#?\s*" + escaped + r"\s*$", re.MULTILINE | re.IGNORECASE)
    text = pattern.sub("", text)
    # Also match breadcrumb-prefixed title lines — Jina keeps the
    # "home > section > title" trail as a run of links immediately
    # followed by the raw title text
    # (``[home](x)[Markets](y)The Title Itself``).
    link_run = r"(?:!?\[[^\]]*\]\((?:[^)(]|\([^)]*\))*\)\s*)+"
    pattern2 = re.compile(
        r"^\s*" + link_run + r"#?\s*" + escaped + r"\s*$",
        re.MULTILINE | re.IGNORECASE,
    )
    text = pattern2.sub("", text)
    # Collapse the blank lines left behind.
    return re.sub(r"\n{3,}", "\n\n", text)


def _is_link_only_line(stripped: str) -> bool:
    """Return True when a line consists solely of markdown links.

    Catches the navigation blocks Jina Reader leaves behind on ad-heavy
    templates — bulleted link lists (``*   [Live TV](url)``), social
    button rows (``[facebook](x)[twitter](y)``), linked images
    (``[![alt](img)](url)``) and empty anchors (``[](url)``). A body
    sentence that merely *contains* a link keeps its text residue and
    is preserved.
    """
    probe = _MD_IMG_LINK_RE.sub("", stripped)
    probe = _MD_LINK_ATOM_RE.sub("", probe)
    return not probe.strip(_LINK_ONLY_RESIDUE_CHARS)


def _link_char_ratio(text: str) -> float:
    """Fraction of ``text`` characters that live inside markdown links."""
    if not text:
        return 0.0
    removed = 0
    for m in _MD_IMG_LINK_RE.finditer(text):
        removed += m.end() - m.start()
    remainder = _MD_IMG_LINK_RE.sub("", text)
    for m in _MD_LINK_ATOM_RE.finditer(remainder):
        removed += m.end() - m.start()
    return removed / max(len(text), 1)


def _strip_boilerplate_lines(text: str) -> str:
    """Drop navigation/footer lines and standalone image/link cruft."""
    if not text:
        return text

    lines_out: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            lines_out.append("")
            continue

        # Match boilerplate on the de-marked form: "## 热门推荐" and
        # "*收起*" are the same noise as their plain-text variants.
        probe = re.sub(r"^#+\s*", "", stripped).strip("* ").strip()

        if _BOILERPLATE_RE.match(stripped) or (probe and _BOILERPLATE_RE.match(probe)):
            continue

        # Short promo / call-to-action lines (QR-code, follow-us).
        if len(stripped) <= _PROMO_LINE_MAX_LEN and _PROMO_LINE_RE.search(stripped):
            continue

        # English boilerplate (Advertisement / Scan to Download /
        # Read Time: … / Published On …) — fullmatch on the probe AND
        # on its de-linked form (so "*   Author: [Name](url)" counts
        # as an ``author: …`` byline, not body) so in-body sentences
        # that merely start with these words survive.
        if probe and len(probe) <= _EN_BOILERPLATE_MAX_LEN:
            delinked = _MD_LINK_ATOM_RE.sub("", probe).strip()
            if _EN_BOILERPLATE_LINE_RE.fullmatch(probe) or (
                delinked and _EN_BOILERPLATE_LINE_RE.fullmatch(delinked)
            ):
                continue

        # Lines made entirely of markdown links (nav lists, social
        # buttons, linked images, empty anchors) — with or without a
        # leading bullet.
        if _is_link_only_line(stripped):
            continue

        # Breadcrumb lines made of links separated by > / | / -.
        if re.match(
            r"^(\[[^\]]+\]\([^)]+\)\s*[>|\-/]\s*)+\[[^\]]+\]\([^)]+\)$",
            stripped,
        ):
            continue

        # Empty bullet separators: "*", "-", "* |", "- -"
        if re.match(r"^[\*\-•]\s*[|\-—\s]*$", stripped):
            continue

        lines_out.append(line)

    return "\n".join(lines_out).strip()


def _normalize_text(text: str) -> str:
    """Normalize text for comparison: lower-case, collapse whitespace."""
    return re.sub(r"\s+", "", text.strip().lower())


# Lines that mark the start of the comment / market-quote / promo /
# disclaimer section at the END of an extracted body (investing.com,
# Reuters syndication, ...). Everything from the first such line is
# site chrome, not article body, so the body is truncated there.
_SECTION_CUT_RE: Final[re.Pattern[str]] = re.compile(
    r"^(#{1,6}\s*)?(latest comments|comment guidelines|most popular( articles)?"
    r"|most active|propicks|comments|risk disclosure|disclaimer|show more"
    r"|indices commodities|related articles|recommended)",
    re.IGNORECASE,
)

# Bare market-quote lines (``51,928.60`` / ``-818.9`` / ``-1.55%``)
# that investing.com dumps as a quotes table after the body.
_QUOTE_NUM_RE: Final[re.Pattern[str]] = re.compile(r"^[+\-]?[\d,.\s]+%?$")

# investing.com page-header navigation lines that survive the
# per-line boilerplate pass because they are plain words, not links.
_HEAD_NAV_RE: Final[re.Pattern[str]] = re.compile(
    r"^(#{1,6}\s*)?(popular searches|please try another search|financial news"
    r"|more in .+|analysis|real time charts|tools|brokers|calendars"
    r"|investment tools|education hub|in this article:?)$",
    re.IGNORECASE,
)
_SIGNIN_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^\*\s*(sign in|free sign up)$", re.IGNORECASE
)
_AUTHOR_BYLINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(author|editor|by)\s*\[", re.IGNORECASE
)
_PUBLISHED_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^published\s+\d{2}/\d{2}/\d{4}", re.IGNORECASE
)


def _strip_section_tail(lines: list[str]) -> list[str]:
    """Truncate the body at the first comment / quote-table / promo /
    disclaimer section heading. investing.com appends ``## Latest
    comments``, a bare market-quote table and a risk-disclosure footer
    after the real body — none of which the per-line boilerplate pass
    can recognise because they are headings and bare numbers."""
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s:
            continue
        if (
            (_SECTION_CUT_RE.match(s) and not _is_lead_sentence(s))
            or s.startswith("|")
            or _QUOTE_NUM_RE.match(s)
        ):
            return lines[:i]
    return lines


def _strip_head_nav_lines(lines: list[str]) -> list[str]:
    """Drop investing.com-style page-header navigation lines
    (``Popular Searches`` / ``Sign In`` / ``Financial News`` / byline
    and publish-date stubs) that the generic per-line pass misses."""
    out: list[str] = []
    for ln in lines:
        s = ln.strip()
        if not s:
            out.append(ln)
            continue
        if (
            _HEAD_NAV_RE.match(s)
            or _SIGNIN_LINE_RE.match(s)
            or _AUTHOR_BYLINE_RE.match(s)
            or _PUBLISHED_LINE_RE.match(s)
            or s.startswith("©")
        ):
            continue
        out.append(ln)
    return out


def _clean_jina_body(raw: str, title: str) -> str:
    """Deterministic cleanup of an extracted Markdown body.

    Handles output from any extraction tier (trafilatura, Jina Reader,
    LLM): strips repeated titles and metadata, removes navigation /
    footer lines, and de-duplicates paragraphs. The result is the real
    article body without calling an LLM.
    """
    text = _strip_think_tags(raw)
    text = _extract_markdown_section(text)
    text = _strip_leading_title_and_metadata(text, title)
    text = _remove_duplicate_title(text, title)
    text = _strip_boilerplate_lines(text)

    # 2026-07-30: drop the page-header navigation and the
    # comment/quote-table/promo/disclaimer tail that investing.com
    # (and Reuters syndication) leave around the real body.
    lines = _strip_head_nav_lines(text.splitlines())
    lines = _strip_section_tail(lines)
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()

    # De-duplicate exact paragraphs that sometimes appear twice (e.g.
    # gov.cn / 21st Century Business Herald renders).
    seen: set[str] = set()
    paragraphs: list[str] = []
    for para in text.split("\n\n"):
        para = para.strip()
        if not para:
            continue
        norm = _normalize_text(para)
        if norm and norm in seen:
            continue
        seen.add(norm)
        paragraphs.append(para)

    return "\n\n".join(paragraphs).strip()


# ---------------------------------------------------------------------------
# Extraction-quality gates (2026-07-29)
# ---------------------------------------------------------------------------

# A cleaned candidate where more than this share of non-empty lines are
# link-only or boilerplate is navigation junk. (A raw link-CHARACTER
# ratio was tried and rejected: sina article bodies legitimately
# hyperlink every company/index mention, which reads as ~80% link
# characters while being perfectly good body text.)
_JUNK_LINE_RATIO: Final[float] = 0.50

# Minimum length for a cleaned extraction to be accepted without
# further confirmation. Shorter candidates are only kept when they
# match the RSS/API body (flash-news confirmation).
_FLASH_MIN_CHARS: Final[int] = 20

# The RSS/API blurb of a genuine flash news item is never longer than
# this; a longer reference body means the page extraction genuinely
# failed (the site has a real, longer article).
_FLASH_MAX_REF_CHARS: Final[int] = 300


def _extraction_is_junk(cleaned: str) -> bool:
    """Heuristic: is a cleaned extraction boilerplate rather than a body?

    Applied to the *cleaned* candidate of each tier. An extraction is
    junk when it is empty, thinner than :data:`MIN_BODY_LENGTH`, or
    mostly link-only / boilerplate lines. Thin candidates are treated
    as junk here so the next tier (Jina) gets a chance at the real body
    — a genuine flash news item is rescued later by
    :func:`_is_confirmed_flash`.
    """
    if not cleaned or not cleaned.strip():
        return True
    if len(cleaned) < MIN_BODY_LENGTH:
        return True
    lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    if lines:
        nav = sum(
            1
            for ln in lines
            if _is_link_only_line(ln) or _BOILERPLATE_RE.match(ln)
        )
        if nav / len(lines) > _JUNK_LINE_RATIO:
            return True
    return False


def _is_confirmed_flash(cleaned: str, ref: str | None) -> bool:
    """Return True when a thin extraction matches the RSS/API body.

    快讯 / flash items (财联社电报, 界面快讯, jiemian EN flashes) are
    legitimately 20-80 characters — both the feed body and the article
    page carry the same one-liner. When the cleaned extraction and the
    stored body/summary agree, the extraction is complete and must not
    be marked ``failed`` (which previously hid the body and showed a
    red alert on the detail page).
    """
    if not cleaned or len(cleaned.strip()) < _FLASH_MIN_CHARS:
        return False
    if not ref:
        return False
    ref = ref.strip()
    if not ref or len(ref) > _FLASH_MAX_REF_CHARS:
        return False
    a = _normalize_text(cleaned)
    b = _normalize_text(ref)
    if not a or not b:
        return False
    if a in b or b in a:
        return True
    import difflib

    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.6


# ---------------------------------------------------------------------------
# Tier 1 / 3 helpers — local extraction and LLM fallback
# ---------------------------------------------------------------------------

_SCRIPT_STYLE_RE: Final[re.Pattern[str]] = re.compile(
    r"<(script|style|noscript)[^>]*>.*?</\1>",
    re.DOTALL | re.IGNORECASE,
)
_HTML_COMMENT_RE: Final[re.Pattern[str]] = re.compile(r"<!--.*?-->", re.DOTALL)
_HTML_TAG_RE2: Final[re.Pattern[str]] = re.compile(r"<[^>]+>")
_WS_RE: Final[re.Pattern[str]] = re.compile(r"[ \t]+")


def _html_to_text(html: str) -> str:
    """Strip raw HTML down to readable text for the LLM fallback tier."""
    text = _SCRIPT_STYLE_RE.sub(" ", html)
    text = _HTML_COMMENT_RE.sub(" ", text)
    text = _HTML_TAG_RE2.sub("\n", text)
    lines = [_WS_RE.sub(" ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _extract_with_trafilatura(html: str, url: str, *, signals: dict | None = None) -> str | None:
    """Tier 1: extract the main article body locally via trafilatura.

    Returns Markdown-ish text, or ``None`` when trafilatura cannot find
    a real body (JS shells, anti-bot pages, non-article HTML).
    """
    try:
        import trafilatura
    except ImportError:  # pragma: no cover - dependency is declared
        if signals is not None:
            signals["local"] = "dependency_missing"
        logger.warning("ContentFetcher: trafilatura not installed, skipping local tier")
        return None
    try:
        return trafilatura.extract(
            html,
            url=url,
            output_format="markdown",
            include_comments=False,
            include_tables=False,
            include_links=False,
            include_images=False,
            favor_precision=True,
            deduplicate=True,
        )
    except Exception:
        if signals is not None:
            signals["local"] = "extractor_error"
        logger.debug("ContentFetcher: trafilatura extraction failed")
        return None


_LLM_EXTRACT_SYSTEM: Final[str] = (
    "你是一个网页正文提取器。输入是一篇新闻网页去掉 HTML 标签后的全文"
    "（可能混有导航、广告、推荐链接、版权信息等噪音）。"
    "你的任务：只输出文章正文纯文本，保留原始语言与段落结构"
    "（段落之间用空行分隔）。"
    "禁止总结、翻译、改写或添加任何评论；除正文外不要输出任何元信息"
    "（不要标题、日期、作者、来源，除非它们本就是正文句子）；"
    "不要输出 ``` 代码块或任何前后缀说明。"
    "如果无法从输入中识别出文章正文，只输出 exactly：NO_CONTENT"
)

# 反爬拦截壳特征（小写匹配）。实测 marketwatch/investing/ft/
# ouestfrance/ndtv_profit 直连返回的 datadome/captcha 页面必含以下
# 特征之一；LLM 对这种壳提取只会浪费 token，必须在送 LLM 前拦掉。
_ANTI_BOT_MARKERS: Final[tuple[str, ...]] = (
    "captcha",
    "datadome",
    "just a moment",
    "access denied",
    "请完成安全验证",
)

# 剥标签后可见文本低于这个长度，不可能是真文章页（拦截壳 / JS 空壳 /
# 短错误页），不送 LLM。
_REAL_PAGE_MIN_TEXT_CHARS: Final[int] = 1500

# tier-3 预处理：在 script/style/noscript 之外整块剔除的噪音标签
# （svg 可能极长；header/footer/nav/form 是纯导航与交互噪音）。
_LLM_STRIP_BLOCK_RE: Final[re.Pattern[str]] = re.compile(
    r"<(script|style|noscript|svg|header|footer|nav|form)\b[^>]*>.*?</\1>",
    re.DOTALL | re.IGNORECASE,
)
# 正文候选块：<article>/<main> 优先，退化到含最多文本的 <div>。
_LLM_ARTICLE_BLOCK_RE: Final[re.Pattern[str]] = re.compile(
    r"<(article|main)\b[^>]*>(.*?)</\1>",
    re.DOTALL | re.IGNORECASE,
)
_LLM_DIV_BLOCK_RE: Final[re.Pattern[str]] = re.compile(
    r"<div\b[^>]*>(.*?)</div>",
    re.DOTALL | re.IGNORECASE,
)
# 候选块可见文本太薄（< 400）时不可信，兜底用整页文本。
_LLM_CANDIDATE_MIN_CHARS: Final[int] = 400


def _llm_extract_enabled() -> bool:
    """tier-3 总开关：``settings.news_content_llm_fallback`` 且环境变量
    ``LLM_EXTRACT_ENABLED`` 未显式关闭（默认开，"0"/"false" 关停，
    便于生产在 LLM 额度紧张时快速止血）。"""
    if not get_settings().news_content_llm_fallback:
        return False
    flag = os.environ.get("LLM_EXTRACT_ENABLED", "").strip().lower()
    return flag not in ("0", "false")


def _is_origin_challenge(html: str) -> bool:
    """Detect explicit 200 interstitials, not third-party widgets or quoted words."""
    head = html[:65536].lower()
    title = re.search(r"<title\b[^>]*>\s*([^<]{1,80})</title\s*>", head)
    if not title or re.search(r"<article\b", head):
        return False
    label = title[1].strip().rstrip(".…")
    if label == "just a moment":
        return "/cdn-cgi/challenge-platform/" in head or "window._cf_chl_opt" in head
    if label == "access denied":
        return bool(
            re.search(r"<h1\b[^>]*>\s*access denied\s*</h1>", head)
            and "you don't have permission" in head
        )
    return label in {"security check", "captcha", "请完成安全验证"} and bool(
        re.search(
            r"""<iframe\b[^>]*\bsrc\s*=\s*["']https://geo\.captcha-delivery\.com/captcha/""", head
        )
    )


def _articlebody_probe(html: str, article: NewsArticle) -> str:
    """Shadow only. Visible DOM candidates are not proof of browser visibility or rights.

    Return a metric name, never article text. No JS, JSON-LD bodies, remote
    resources, second download, or follow-up work. Bound the parser and input.
    """
    if len(html) > 256_000:
        return "body_probe_skipped"
    lowered = html.lower()
    if "articlebody" not in lowered or "itemprop" not in lowered:
        return "body_probe_absent"
    if any(
        word in lowered
        for word in (
            *_ANTI_BOT_MARKERS,
            "paywall",
            "subscri",
            "sign in",
            "log in",
            "login",
            "register to read",
            "会员",
            "订阅",
            "登录",
            "付费",
            "nosnippet",
            "noarchive",
            "members only",
            "premium content",
        )
    ) or re.search(r"""isaccessibleforfree["']?\s*:\s*["']?false""", lowered):
        return "body_probe_restricted"

    from lxml import etree

    doc = etree.fromstring(
        html.encode("utf-8"),
        etree.HTMLParser(encoding="utf-8", no_network=True, remove_comments=True, huge_tree=False),
    )
    if doc is None or sum(1 for _ in doc.iter()) > 4096:
        return "body_probe_skipped"
    if any(
        node.get("content", "").strip().lower() != "true"
        for node in doc.findall(".//*[@itemprop='isAccessibleForFree']")
    ):
        return "body_probe_restricted"
    articles = doc.findall(".//article")
    bodies = doc.findall(".//*[@itemprop='articleBody']")
    if len(articles) != 1 or len(bodies) != 1:
        return "body_probe_unusable"
    body = bodies[0]
    if body.tag not in ("div", "section") or articles[0] not in body.iterancestors():
        return "body_probe_unusable"
    headings = articles[0].findall(".//h1")
    if len(headings) != 1:
        return "body_probe_mismatch"
    for node in (*body.iterancestors(), *body.iter(), *headings[0].iterancestors(), headings[0]):
        if (
            node.tag in ("noscript", "template", "dialog", "details", "aside", "nav")
            or any(k in node.attrib for k in ("hidden", "style", "inert"))
            or node.get("aria-hidden", "").lower() == "true"
            or re.search(
                r"hidden|invisible|d-none|sr-only|visually-hide", node.get("class", ""), re.I
            )
        ):
            return "body_probe_restricted"
    links = doc.findall("./head/link[@rel='canonical']")
    dates = doc.findall("./head/meta[@property='article:published_time']")
    if (
        len(links) != 1
        or links[0].get("href") != article.url
        or len(headings[0])
        or (headings[0].text or "").split() != article.title.split()
        or len(dates) != 1
        or not article.published_at
    ):
        return "body_probe_mismatch"
    try:
        stamp = datetime.fromisoformat(dates[0].get("content", ""))
        published = article.published_at
        if published.tzinfo is None:
            published = published.replace(tzinfo=UTC)
        if stamp.tzinfo is None or stamp.astimezone(UTC) != published:
            return "body_probe_mismatch"
    except (ValueError, OverflowError):
        return "body_probe_mismatch"
    # Only plain visible paragraph nodes. Avoid accidentally accepting HTML
    # metadata, captions, scripts, nested widgets or navigation as prose.
    if (
        (body.text or "").strip()
        or not 2 <= len(body) <= 100
        or any(p.tag != "p" or len(p) or (p.tail or "").strip() for p in body)
    ):
        return "body_probe_unusable"
    paragraphs = [" ".join((p.text or "").split()) for p in body]
    if len({p for p in paragraphs if len(p) >= 40}) < 2:
        return "body_probe_unusable"
    text = "\n\n".join(paragraphs)
    if (
        len(text) > 20_000
        or _clean_jina_body(text, article.title) != text
        or _extraction_is_junk(text)
    ):
        return "body_probe_unusable"
    return "body_probe_candidate"


def _looks_like_real_page(html: str | None) -> bool:
    """判定直连拿到的是真文章页还是反爬拦截壳（独立可测）。

    HTTP 状态码由 :meth:`ContentFetcher._fetch_html` 保证（>=400 根本
    不会到这里）；这里要求 HTML 文本不含 captcha/datadome 等拦截特征，
    且剥标签后的可见文本达到 1500 字符——真文章页几乎必然满足，
    拦截壳 / JS 空壳 / 短错误页不满足。
    """
    if not html:
        return False
    lowered = html.lower()
    if any(marker in lowered for marker in _ANTI_BOT_MARKERS):
        return False
    return len(_html_to_text(html)) >= _REAL_PAGE_MIN_TEXT_CHARS


def _preprocess_html_for_llm(html: str) -> str:
    """HTML → 送进 LLM 的纯文本（控制 token 成本）。

    先整块剔除 script/style/noscript/svg/header/footer/nav/form，再
    优先取 ``<article>``/``<main>`` 候选块（多个取可见文本最多者），
    都没有时取含文本最多的 ``<div>``，候选块太薄则兜底整页；最后
    纯文本化并截断到 ~12000 字符（保留头部，超长截尾）。
    """
    cleaned = _LLM_STRIP_BLOCK_RE.sub(" ", html)
    candidates = [m.group(2) for m in _LLM_ARTICLE_BLOCK_RE.finditer(cleaned)]
    if not candidates:
        candidates = [m.group(1) for m in _LLM_DIV_BLOCK_RE.finditer(cleaned)]
    best_text = ""
    for cand in candidates:
        cand_text = _html_to_text(cand)
        if len(cand_text) > len(best_text):
            best_text = cand_text
    text = best_text if len(best_text) >= _LLM_CANDIDATE_MIN_CHARS else _html_to_text(cleaned)
    return text[:_LLM_MAX_INPUT_CHARS]


def _extract_with_llm(
    page_text: str, title: str, *, article_id: int | None = None
) -> str | None:
    """Tier 3: ask the configured LLM provider to isolate the body.

    The output is validated (NO_CONTENT 哨兵 / 长度下限 / 拒答话术 /
    输入输出长度比 / think-tag strip) and still goes through the
    deterministic cleaner afterwards, so a hallucinated or truncated
    answer degrades to a plain fetch failure instead of poisoning the
    cache. LLM 调用整体包 try/except，绝不向上抛。
    """
    try:
        from app.services.llm import get_llm_provider

        provider = get_llm_provider()
        if not provider.is_available:
            logger.info(
                "ContentFetcher: llm_extract skip article=%s — provider 不可用",
                article_id,
            )
            return None
        prompt = (
            f"文章标题：{title}\n\n"
            f"网页全文（已去标签，可能含噪音）：\n{page_text[:_LLM_MAX_INPUT_CHARS]}\n\n"
            "请只输出该文章的正文纯文本；若无法识别正文，只输出 NO_CONTENT。"
        )
        output = provider.complete(
            prompt,
            system=_LLM_EXTRACT_SYSTEM,
            max_tokens=4096,
            temperature=0.1,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "ContentFetcher: llm_extract fail article=%s error=%s",
            article_id, exc,
        )
        return None

    def _reject(reason: str, chars: int = 0) -> None:
        logger.info(
            "ContentFetcher: llm_extract fail article=%s reason=%s chars=%d",
            article_id, reason, chars,
        )

    if not output:
        _reject("empty")
        return None
    output = _strip_think_tags(output).strip()
    # Strip a markdown code fence if the model wrapped the answer anyway.
    if output.startswith("```"):
        output = re.sub(r"^```[a-zA-Z]*\n?", "", output)
        output = re.sub(r"\n?```$", "", output).strip()
    # 模型按约定在无法识别正文时只回 NO_CONTENT —— 直接判负。
    if output.upper().startswith("NO_CONTENT"):
        _reject("no_content")
        return None
    # 拒答/道歉话术不是正文，写进缓存就是毒数据。
    if output.startswith(("抱歉", "无法")):
        _reject("refusal", len(output))
        return None
    if len(output) < _LLM_MIN_OUTPUT_CHARS:
        _reject("too_short", len(output))
        return None
    if len(output) < len(page_text[:_LLM_MAX_INPUT_CHARS]) * _LLM_MIN_OUTPUT_RATIO:
        _reject("output_input_ratio", len(output))
        return None
    logger.info(
        "ContentFetcher: llm_extract success article=%s chars=%d",
        article_id, len(output),
    )
    return output


# ---------------------------------------------------------------------------
# Public types
# ---------------------------------------------------------------------------

@dataclass
class FetchResult:
    """Outcome of a :meth:`ContentFetcher.fetch` call."""

    success: bool
    content: str | None
    cached: bool
    error: str | None = None
    # AI-cleanup observability (M22-3, 2026-07-05). One of
    # ``"cleaned" | "skipped" | "failed" | "not_attempted" | None``.
    # ``None`` here means the fetcher did not actually call the AI
    # step (e.g. cache hit or Jina failed) — the row's
    # ``ai_cleanup_status`` keeps whatever value it already had so we do
    # not stomp a historical success.
    ai_cleanup_status: str | None = None
    persisted: bool = False


class ContentFetcher:
    """Lazy on-demand article-body fetcher.

    The class is intentionally cheap to instantiate — it carries no
    state beyond a reference to the SQLAlchemy session. Construct one
    per request and discard.
    """

    def __init__(self, db: Session, *, observe_body_markers: bool = False) -> None:
        self.db = db
        self.observe_body_markers = observe_body_markers
        self.origin_outcome: str | None = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def fetch(self, article_id: int, *, force: bool = False) -> FetchResult:
        """Return full body for ``article_id``.

        Parameters
        ----------
        article_id:
            Primary key of the ``news_article`` row.
        force:
            If ``True``, ignore the cache TTL and re-fetch every time.
            Useful for tests.

        Returns
        -------
        :class:`FetchResult` — ``success=False`` means the upstream
        call failed and the caller should fall back to ``article.body``.
        """
        self.origin_outcome = None
        self.origin_http = None
        self.local_result = None
        self.kept_lead = False
        self.body_probe = None
        self.access_uncertain = False
        self.publisher_section = None
        self._section_eligible = False
        self._probe_eligible = False
        self._response_signals = {}
        article = self.db.get(NewsArticle, article_id)
        if article is None:
            return FetchResult(success=False, content=None, cached=False,
                               error="article not found")
        if article.source in LINK_ONLY_SOURCES or preview(article):
            return FetchResult(success=False, content=None, cached=False, error="请前往原文阅读")
        if isinstance(article.engagement, dict) and article.engagement.get("feed_only_reason"):
            return FetchResult(False, article.body, False, error="仅有来源说明或摘录，请前往原文阅读")
        if not article.url:
            return FetchResult(success=False, content=None, cached=False,
                               error="article has no url")

        # 1) Cache hit: still fresh and not empty. A flattened cache
        # entry (long body, zero newlines — RSS ingest stripped the
        # block-level tags, e.g. huxiu) does NOT count as a hit: the
        # paragraph structure is gone, so we fall through and let the
        # extraction tiers rebuild it from the article page.
        if (
            not force
            and self._is_cache_fresh(article)
            and not invalid_text(article.full_content)
            and not ranking_start(article.source, article.full_content)
            and not _looks_flattened(article.full_content)
        ):
            return FetchResult(
                success=True,
                content=article.full_content,
                cached=True,
                ai_cleanup_status=article.ai_cleanup_status,
            )
        if not force and _looks_flattened(article.full_content):
            logger.info(
                "ContentFetcher: cached body for article %s is flattened "
                "(no paragraph breaks), re-extracting",
                article_id,
            )

        if origin_pause.paused([origin_pause.host(article.url)]):
            self.origin_outcome = "origin_paused"
            return FetchResult(False, None, False, error="来源暂缓访问，请稍后再试")

        # 2) Tiered extraction: local trafilatura → Jina Reader → LLM.
        md: str | None = None
        method: str | None = None
        last_error = "all extraction tiers failed"

        self._check_section = (
            article.source in publisher_sections.SUPPORTED
            and not article.full_content
            and os.getenv("NEWS_VISIBLE_PARAGRAPHS", "1") == "1"
            and os.getenv("NEWS_PUBLISHER_SECTIONS", "1") == "1"
        )
        html = self._fetch_html(article.url)
        try:
            signals = page_signals(html,self.origin_outcome,self.origin_http)
        except (ValueError, TypeError, RecursionError):
            signals = {"origin":"parse_failed"}
        signals.update(self._response_signals)
        article._reading_signals = signals
        if html and not signals.get("marker") and explicit_access_limit(html):
            # A restriction can belong to a related story. Stop all tiers for
            # this attempt without permanently blacklisting the article.
            self.access_uncertain = True
            if not article.full_content:
                # Without this clock, the scheduled drain consumes every
                # remaining attempt at ten-minute intervals.
                article.ai_cleaned_at = datetime.now(tz=UTC)
                article.ai_cleanup_status = "failed"
            self._record_attempt_outcome(article, succeeded=False)
            stamp(article, "fetch", "access_uncertain", "")
            self.db.commit()
            return FetchResult(False, None, False, error="页面标注了访问限制，未尝试其他提取方式")
        if signals.get("marker"):
            stamp(article,"fetch",signals["marker"],"")
            self.db.commit()
            return FetchResult(False,None,False,error="来源显示访问限制，已停止尝试")
        denied = self.origin_outcome in {"origin_denied", "origin_limited", "origin_challenge"}
        if denied:
            last_error = self.origin_outcome
        if self.origin_http == 206:
            # A range is incomplete even if it contains several paragraphs.
            # Never pass this partial response to either local or LLM extraction.
            signals["partial_response"] = True
            self.local_result = "local_empty"
            html = None
        tier1_md: str | None = None
        if html:
            candidate = ""
            tier1_md = _extract_with_trafilatura(html, article.url, signals=signals)
            self.local_result = "local_empty"
            signals.setdefault("local", "no_output")
            if tier1_md:
                # 2026-07-29: validate the local extraction before
                # accepting it. Trafilatura sometimes returns the
                # sidebar/promo block instead of the article (sina) or
                # an anti-bot interstitial stub (mp.weixin CAPTCHA
                # page); accepting that output used to block the Jina
                # tier entirely and poisoned ``full_content`` with
                # navigation junk. Junk candidates fall through, but
                # are kept as a last resort so a thin-but-legit flash
                # body still reaches the flash check below when every
                # other tier fails.
                candidate = _clean_jina_body(tier1_md, article.title)
                signals.update(raw_chars=len(tier1_md), clean_chars=len(candidate))
                if not _extraction_is_junk(candidate):
                    lead = candidate.partition("\n")[0].strip()
                    self.kept_lead = _is_lead_sentence(lead) and bool(_METADATA_RE.match(lead))
                    md = tier1_md
                    method = "trafilatura"
                    self.local_result = "local_candidate"
                    signals["local"] = "candidate"
                else:
                    self.local_result = "local_short_or_junk"
                    if not candidate.strip():
                        signals["local"] = "cleaned_empty"
                    elif len(candidate) < MIN_BODY_LENGTH:
                        signals["local"] = "short"
                    else:
                        signals["local"] = "navigation"
                    logger.info(
                        "ContentFetcher: tier-1 extraction for article %s "
                        "looks like boilerplate, falling through to Jina",
                        article_id,
                    )

            if not md and self._probe_eligible:
                try:
                    self.body_probe = _articlebody_probe(html, article)
                except Exception:  # Observability cannot affect extraction or retries.
                    self.body_probe = "body_probe_error"
                signals["probe"] = self.body_probe
                if os.getenv("NEWS_VISIBLE_PARAGRAPHS", "1") == "1":
                    # Independent of the shadow articleBody probe. No requests
                    # or script payloads; the original feed lead must agree.
                    try:
                        state, text = visible_paragraphs(html, article, MAX_CONTENT_CHARS)
                        if text and (
                            _clean_jina_body(text, article.title) != text
                            or _extraction_is_junk(text)
                        ):
                            state, text = "cleanup_mismatch", None
                    except (TypeError, ValueError, OverflowError, SyntaxError):
                        state, text = "parse_error", None
                    signals["paragraphs_check"] = state
                    if text:
                        md, method = text, "visible_paragraphs"

            # A normal local extraction can still be a complete publisher
            # dispatch. Validate its identity against the same HTML, retaining
            # the ordinary extraction as unverified if the template disagrees.
            verify_flash = (
                article.source == "jiemian"
                and method == "trafilatura"
                and MIN_BODY_LENGTH <= len(candidate) < 240
            )
            if self._section_eligible and (not md or verify_flash):
                # Public templates are checked on the exact same direct 200
                # response. Never use a copy, redirect, script or partial page.
                try:
                    text = publisher_sections.public_section(
                        html, article, candidate, MAX_CONTENT_CHARS
                    )
                    if text and _clean_jina_body(text, article.title) == text and (
                        article.source == "jiemian" or not _extraction_is_junk(text)
                    ):
                        md = text
                        method = (
                            "publisher_flash" if article.source == "jiemian" else "publisher_prose"
                        )
                        self.publisher_section = method
                    signals["section_check"] = "matched" if self.publisher_section else "unconfirmed"
                except (TypeError, ValueError, OverflowError, RecursionError, SyntaxError):
                    signals["section_check"] = "parse_error"

        if not md and not denied:
            try:
                md = self._call_jina(article.url)
                if md:
                    method = "jina"
                else:
                    last_error = "empty response from Jina Reader"
            except _JinaError as exc:
                last_error = str(exc)
                logger.warning(
                    "ContentFetcher: jina failed for article %s url=%s: %s",
                    article_id, article.url, exc,
                )

        # Tier 3 — LLM 提取冗余层（2026-08-01）：tier-1 失败且 Jina
        # 不可用（断路器开 / 调用失败 / 402 余额耗尽）时，对直连拿到的
        # 真页面做 LLM 正文提取。反爬拦截壳在真页面门内被拦掉，不烧
        # token。
        if not md and not denied:
            llm_md = self._extract_with_llm_tier(article, html)
            if llm_md:
                md = llm_md
                method = "llm"

        if not md and tier1_md:
            # Every stronger tier failed — reuse the junky/thin local
            # extraction so the flash confirmation / failure bookkeeping
            # below still sees the best available candidate.
            md = tier1_md
            method = "trafilatura"

        signals["selected_tier"] = method or "none"
        if not md:
            logger.warning(
                "ContentFetcher: no body extracted for article %s url=%s: %s",
                article_id, article.url, last_error,
            )
            # 2026-07-29: record the failed attempt. Previously total
            # extraction failures wrote nothing, so ops could not tell
            # "never attempted" apart from "permanently failing" — 624
            # investing.com rows were invisible retries. The row stays
            # ``full_content IS NULL`` so the 10-minute drain keeps
            # retrying; only the observability fields are set.
            article.ai_cleaned_at = datetime.now(tz=UTC)
            article.ai_cleanup_status = "failed"
            # 2026-08-17: count the failed attempt so the drain stops
            # picking permanently-failing rows at the cap.
            self._record_attempt_outcome(article, succeeded=False)
            stamp(article, "fetch", self.origin_outcome if self.origin_outcome and not html else "empty_extraction", "")
            try:
                self.db.commit()
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "ContentFetcher: db commit failed for article %s: %s",
                    article_id, exc,
                )
                self.db.rollback()
            return FetchResult(success=False, content=None, cached=False,
                               error=last_error, ai_cleanup_status="failed")

        logger.info(
            "ContentFetcher: extracted body for article %s via %s",
            article_id, method,
        )

        # 3) Clean the extracted Markdown deterministically (no LLM). This
        # avoids the <think> / duplicate-title / no-body problems we saw
        # with the DeepSeek extraction prompt.
        cleaned = _clean_jina_body(md, article.title)

        # 3b) 繁→简转换（2026-08-01）：台湾/香港 zh 源（zhb_/zhx_ 等）
        # 补抓回来的正文是繁体。放在入库前的唯一汇合点，快讯确认
        # （4a）和正常存储（6）两条路径都能覆盖。仅当中文文章且检出
        # 繁体特征时生效；已是简体 / 非中文文章原样通过。
        cleaned = convert_article_text_fields(
            {"full_content": cleaned}, language=article.language
        )["full_content"]

        if boundary := ranking_start(article.source, cleaned):
            # Never validate a flash or a stored excerpt using the length of adjacent headlines.
            prefix = cleaned[:boundary.start()].strip()
            ref = (article.body or article.summary or "").strip()
            if not prefix or (len(prefix) < 240 and not _is_confirmed_flash(prefix, ref)) or (
                len(prefix) >= 240 and not re.search(r"[。！？.][”’）】]*$", prefix)
            ):
                self._record_attempt_outcome(article, succeeded=False)
                if not article.full_content or ranking_start(article.source, article.full_content):
                    article.ai_cleanup_status = "failed"
                    article.ai_cleaned_at = datetime.now(tz=UTC)
                    stamp(article, "fetch", "ranking_tail", prefix)
                self.db.commit()
                return FetchResult(False, None, False, error="剔除热门排行后未确认正文，请核对原文")
            cleaned = prefix

        # A template or shorter publisher preview is not a flash. Preserve
        # any earlier body and do not queue another attempt for this page.
        if reason := invalid_text(cleaned):
            self._record_attempt_outcome(article, succeeded=False)
            if not article.full_content or invalid_text(article.full_content):
                article.ai_cleanup_status = "failed"
                article.ai_cleaned_at = datetime.now(tz=UTC)
            stamp(article, "fetch", reason, cleaned)
            self.db.commit()
            return FetchResult(False, None, False, error="页面仅有声明或访问提示，未取得正文")
        if reason := rejected_page(article, cleaned):
            if not article.full_content and (article.engagement is None or isinstance(article.engagement, dict)):
                article.engagement = {**(article.engagement or {}), "feed_only_reason": reason}
                stamp(article, "fetch", reason, cleaned)
                try:
                    self.db.commit()
                except Exception:
                    self.db.rollback()
                    raise
            return FetchResult(False, article.body, False, error="保留来源摘录，网页未提供可用正文")

        # 4) Validate the cleaned body.
        # 4a) Flash-news confirmation (2026-07-29): 快讯 items are
        # legitimately 20-80 chars. When the cleaned extraction agrees
        # with the RSS/API body, store it as the full content instead of
        # failing — the red "extraction failed" alert on flash items was
        # a false positive (e.g. jiemian / cls one-liners).
        ref_body = article.body or article.summary
        if len(cleaned) < MIN_BODY_LENGTH and (
            _is_confirmed_flash(cleaned, ref_body)
            or (method == "publisher_flash" and cleaned == md)
        ):
            article.full_content = cleaned
            article.full_content_fetched_at = datetime.now(tz=UTC)
            article.ai_cleaned_at = datetime.now(tz=UTC)
            article.ai_cleanup_status = "cleaned"
            self._record_attempt_outcome(article, succeeded=True)
            stamp(article, "fetch")
            try:
                self.db.commit()
                persisted = True
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "ContentFetcher: db commit failed for article %s: %s",
                    article_id, exc,
                )
                self.db.rollback()
                persisted = False
            return FetchResult(
                success=True,
                persisted=persisted,
                content=cleaned,
                cached=False,
                ai_cleanup_status="cleaned",
            )

        # 4b) Too short, or still navigation junk after cleaning: treat
        # the fetch as a soft failure — report it, record the status for
        # the ops dashboard, and DO NOT cache the useless raw Jina
        # Markdown (it would just show the title + date and no body).
        # The API layer will fall back to ``article.summary`` / ``body``.
        if len(cleaned) < MIN_BODY_LENGTH or _extraction_is_junk(cleaned):
            logger.warning(
                "ContentFetcher: cleaned body unusable for article %s "
                "(len=%d), treating as extraction failure",
                article_id, len(cleaned),
            )
            article.ai_cleaned_at = datetime.now(tz=UTC)
            article.ai_cleanup_status = "failed"
            self._record_attempt_outcome(article, succeeded=False)
            stamp(article, "fetch", "thin_or_junk", cleaned)
            try:
                self.db.commit()
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "ContentFetcher: db commit failed for article %s: %s",
                    article_id, exc,
                )
                self.db.rollback()
            return FetchResult(
                success=False,
                content=article.summary or article.body,
                cached=False,
                error=(
                    f"{'Jina' if method == 'jina' else 'Extraction'} returned a near-empty body (likely missing the main "
                    "article text); kept the summary as fallback"
                ),
                ai_cleanup_status="failed",
            )

        content = cleaned
        ai_status = "cleaned"

        # 5) Safety truncate.
        truncated = False
        if len(content) > MAX_CONTENT_CHARS:
            signals.update(storage_clipped=True, original_chars=len(content))
            content = content[:MAX_CONTENT_CHARS]
            truncated = True
            logger.info(
                "ContentFetcher: truncated article %s to %d chars",
                article_id, MAX_CONTENT_CHARS,
            )

        # 6) Store back to DB, including the cleanup status.
        article.full_content = content
        article.full_content_fetched_at = datetime.now(tz=UTC)
        article.ai_cleaned_at = datetime.now(tz=UTC)
        article.ai_cleanup_status = ai_status
        self._record_attempt_outcome(article, succeeded=True)
        stamp(article, "fetch")
        persisted = False
        try:
            self.db.commit()
            persisted = True
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "ContentFetcher: db commit failed for article %s: %s",
                article_id, exc,
            )
            self.db.rollback()
            # Still return the content — caller got their answer.

        if truncated:
            content = content + "\n\n*[内容已截断，仅展示前 " \
                f"{MAX_CONTENT_CHARS} 字]*"

        return FetchResult(
            success=True,
            content=content,
            cached=False,
            persisted=persisted,
            ai_cleanup_status=ai_status,
        )

    def invalidate(self, article_id: int) -> bool:
        """Clear cached ``full_content`` for ``article_id``.

        Returns ``True`` if a row was actually updated.
        """
        article = self.db.get(NewsArticle, article_id)
        if article is None:
            return False
        article.full_content = None
        article.full_content_fetched_at = None
        try:
            self.db.commit()
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "ContentFetcher: invalidate commit failed article %s: %s",
                article_id, exc,
            )
            self.db.rollback()
            return False

    def _record_attempt_outcome(self, article: NewsArticle, *, succeeded: bool) -> None:
        """Update ``fulltext_attempts`` after a fetch pass; never raises.

        Success resets the counter so a later re-fetch (stale cache,
        flattened body) gets a fresh budget; failure increments it, and
        the drain stops selecting the row at ``_MAX_FULLTEXT_ATTEMPTS``.
        """
        try:
            if succeeded:
                if article.fulltext_attempts:
                    article.fulltext_attempts = 0
            else:
                article.fulltext_attempts = (article.fulltext_attempts or 0) + 1
        except Exception as exc:  # pragma: no cover - defensive
            logger.info(
                "ContentFetcher: fulltext_attempts update failed for %s: %s",
                article.id, exc,
            )

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    def _extract_with_llm_tier(
        self, article: NewsArticle, html: str | None
    ) -> str | None:
        """Tier 3 — LLM 提取冗余层（2026-08-01）。

        只复用本次已取得的原站 HTML。拉取失败留给下一次合规调度，
        避免在同一次失败中立即重试或绕过跨批冷却。
        """
        if not html or not _llm_extract_enabled():
            return None
        # 重要性门（2026-10-12 token 治理）：LLM 兜底单篇可达 ~8k tok，
        # 只对分类管线判定为重要的文章开火；NULL（未落章）不烧，等
        # drain 在落章后捡回。门槛与正文翻译/摘要门对齐。
        min_importance = get_settings().news_content_llm_min_importance
        if article.importance is None or article.importance < min_importance:
            logger.info(
                "ContentFetcher: llm_extract skip article=%s — importance=%s 低于门 %d",
                article.id,
                article.importance,
                min_importance,
            )
            return None
        if not _looks_like_real_page(html):
            logger.info(
                "ContentFetcher: llm_extract skip article=%s — 直连页面非真页面"
                "（反爬拦截壳或可见文本不足）",
                article.id,
            )
            return None
        page_text = _preprocess_html_for_llm(html)
        if len(page_text) >= _LLM_MAX_INPUT_CHARS:
            # An extraction of a capped prefix cannot establish completeness.
            article._reading_signals["llm_input_at_limit"] = True
            return None
        return _extract_with_llm(page_text, article.title, article_id=article.id)

    def _is_cache_fresh(self, article: NewsArticle) -> bool:
        if not article.full_content or not article.full_content_fetched_at:
            return False
        fetched_at = article.full_content_fetched_at
        if fetched_at.tzinfo is None:
            fetched_at = fetched_at.replace(tzinfo=UTC)
        return datetime.now(tz=UTC) - fetched_at < CACHE_TTL

    def _fetch_html(self, url: str) -> str | None:
        """Download the raw page HTML for the local / LLM tiers.

        Returns ``None`` on any network or HTTP failure — the caller
        simply falls through to the next tier.
        """
        try:
            response = httpx.get(
                url,
                headers={"User-Agent": _HTML_USER_AGENT},
                timeout=HTML_REQUEST_TIMEOUT,
                follow_redirects=True,
            )
        except httpx.HTTPError as exc:
            self.origin_outcome = "origin_network"
            logger.debug("ContentFetcher: html download failed for %s: %s", url, exc)
            return None
        self.origin_http = response.status_code
        if response.status_code >= 400:
            paused = origin_pause.record(url, response)
            if response.status_code == 429 or (response.status_code == 503 and paused):
                self.origin_outcome = "origin_limited"
            elif response.status_code in (401, 402, 403, 451):
                self.origin_outcome = "origin_denied"
            else:
                self.origin_outcome = "origin_http_error"
            logger.debug(
                "ContentFetcher: html download http %s for %s",
                response.status_code, url,
            )
            return None
        if response.status_code == 200 and _is_origin_challenge(response.text):
            origin_pause.record(url, response, challenge=True)
            self.origin_outcome = "origin_challenge"
            return None
        probe = getattr(self, "observe_body_markers", False)
        section = getattr(self, "_check_section", False)
        if (probe or section) and response.status_code == 200:
            try:
                media = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
                direct = str(response.url) == url and not getattr(response, "history", ())
                self._probe_eligible = probe and direct and media == "text/html"
                self._section_eligible = section and direct and media == "text/html"
                # Store only a fixed category, no redirect URLs or raw headers.
                self._response_signals = {
                    "media": {
                        "text/html": "html",
                        "application/xhtml+xml": "xhtml",
                        "application/json": "json",
                        "text/plain": "plain",
                        "": "missing",
                    }.get(media, "other"),
                    "direct": direct,
                }
            except (AttributeError, RuntimeError):
                self._probe_eligible = False
        self.origin_outcome = "origin_html" if response.text else "origin_empty"
        return response.text or None

    def _call_jina(self, url: str) -> str:
        """Call Jina Reader and return the Markdown body.

        We ask for ``text/plain`` so Jina returns the structured header
        block (Title, URL Source, Published Time, Markdown Content) which
        makes it easy to separate the real article body from page
        metadata.

        Raises :class:`_JinaError` on any non-success outcome.
        """
        # Circuit breaker: a tripped breaker (balance exhausted / rate
        # limited / domain blocked) fails fast instead of burning a
        # network call per backlog row.
        if reason := _jina_breaker_open():
            raise _JinaError(reason)

        endpoint = f"{JINA_READER_URL}/{url}"
        headers = {
            # Ask Jina for plain text with the structured header block.
            # The Markdown body lives under ``Markdown Content:``.
            "Accept": "text/plain",
            "User-Agent": "AD-Research/1.0 (+https://r.jina.ai)",
        }
        # 2026-07-29: optional API key. Jina blocks *anonymous* access
        # to abuse-heavy domains (investing.com returns HTTP 403
        # "AbuseAlleviationError" without a key); an authenticated key
        # lifts that block and raises the rate limit. Leave empty to
        # keep the free anonymous tier.
        api_key = (get_settings().jina_api_key or "").strip()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        try:
            response = httpx.get(
                endpoint,
                headers=headers,
                timeout=REQUEST_TIMEOUT,
                follow_redirects=True,
            )
        except httpx.TimeoutException as exc:
            raise _JinaError(f"timeout after {REQUEST_TIMEOUT}s") from exc
        except httpx.HTTPError as exc:
            raise _JinaError(f"http error: {exc}") from exc

        if response.status_code >= 400:
            # 402 / 429 / 403 trip the circuit breaker so subsequent
            # calls fail fast with an actionable reason.
            if response.status_code in _JINA_BREAKER_COOLDOWN_SEC:
                reason = _trip_jina_breaker(response.status_code, response.text)
                raise _JinaError(reason)
            raise _JinaError(
                f"jina returned http {response.status_code}"
            )

        if response.status_code != 200:
            raise _JinaError("incomplete reader response")
        return response.text or ""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class _JinaError(Exception):
    """Wraps any failure from the Jina Reader call so the public API
    stays httpx-agnostic.
    """
