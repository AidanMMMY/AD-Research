"""Versioned reading receipts. Passing means usable text, never a verified claim."""

import hashlib
import re
from datetime import UTC, datetime
from urllib.parse import urlsplit

from app.services.news.translation_input import translation_restriction
from app.services.news.world_feeds import LINK_ONLY_SOURCES

VERSION = 1
DIRECT_HOSTS = {
    "global_tmtpost": "tmtpost.com",
    "global_eastmoney_rss": "eastmoney.com",
    "huxiu": "huxiu.com",
}
# Match a complete boilerplate paragraph, not an isolated word such as "投资".
_NOTICE = re.compile(
    r"^(?:注[：:]?\s*本产品为内容资讯产品|声明[：:]?$|(?:[1-9][、.．]\s*)?财联社VIP各?专栏产品"
    r"|免责声明[：:]|风险提示[：:]\s*投资有风险|本文不构成投资建议|版权声明[：:]"
    r"|all rights reserved\b|this (?:article|content) is for informational purposes only\b)",
    re.I,
)
_WALL = re.compile(
    r"^(?:订阅后(?:可)?阅读|登录后(?:可)?阅读|付费解锁|会员专享|请登录后查看|仅限订阅用户"
    r"|subscribe to (?:continue|read)|sign in to (?:continue|read)|access denied"
    r"|verify you are human|enable javascript and cookies)\b",
    re.I,
)
_CLS = re.compile(r"财联社VIP各?专栏产品|本产品为内容资讯产品")
CONTINUATION = r"(下转|转至|上接|接上)[ 　]*第?[ 　]*[A-Za-z]?[0-9０-９一二三四五六七八九十百]+[ 　]*[版页]"
_TRAILER = re.compile(r"(?:\.\.\.|…|展开剩余|继续阅读|阅读全文|read more)[。\s]*$", re.I)


def invalid_text(text):
    """Detect empty shells even when they exceed the length check."""
    if not text:
        return None
    parts = [p.strip() for p in text.strip().splitlines() if p.strip()]
    if not parts:
        return None
    if any(_WALL.match(p) or re.match(r"付费用户(?:专享|可见|可读|才能阅读)", p) for p in parts):
        return "access_notice"
    if all(_NOTICE.match(p) for p in parts):
        return "notice_only"
    if _CLS.search(text):
        remaining = "".join(p for p in parts if not _NOTICE.match(p))
        if len(remaining) < 60:
            return "notice_only"
    return None


def notice_quote(text):
    return bool(
        invalid_text(text)
        or re.search(
            r"非对相关公司的推荐建议|一经订阅概不退款|仅为资讯价值展示|据此作出任何投资决策|"
            r"投资有风险，入市需谨慎|未经书面授权.{0,30}禁止转载|all rights reserved",
            text,
            re.I,
        )
    )


def usable(text):
    return text if text and not invalid_text(text) else None


def direct(row, text):
    """Known feed content fields only. A summary, URL or mere length is insufficient."""
    meta = row.engagement if isinstance(row.engagement, dict) else {}
    if meta.get("feed_only_reason") or meta.get("feed_text_kind") not in (None, "rss_encoded"):
        return False
    try:
        host = urlsplit(row.url or "").hostname or ""
    except ValueError:
        return False
    domain = DIRECT_HOSTS.get(row.source)
    named = domain and (host == domain or host.endswith("." + domain))
    if row.source == "hk_isd_zh":
        extra = meta.get("extra")
        if not (host == "www.info.gov.hk" and isinstance(extra, dict)
                and extra.get("verified_rss") == "https://www.info.gov.hk/gia/rss/general_zh.xml"
                and extra.get("original_sha256") == hashlib.sha256(text.encode()).hexdigest()):
            return False
        named = True
    return (
        (named or meta.get("feed_text_kind") == "rss_encoded")
        and 600 <= len(text) < 8000
        and (row.body or "").strip() == text
        and len(re.findall(r"[。！？]|[.!?](?:\s|$)", text)) >= 4
        and len(set(text.split())) >= 4
    )


# Identical Python and SQL boundaries. This is a dated list, not a mention of rankings.
RANKING = r"(^|[\r\n])[ #\t]*热门排行[ \t]*[A-Za-z]{3,9}[ \t]+[0-9]{1,2}[ \t\r\n]+- "


def ranking_start(source, body):
    if source == "jiemian" and body and "热门排行" in body:
        return re.search(RANKING, body)
    return None


def classify(row):
    meta = row.engagement if isinstance(row.engagement, dict) else {}
    if meta.get("reading_hold") in HELD:
        return meta["reading_hold"]
    if preview(row):
        return "vip_preview"
    if row.source in LINK_ONLY_SOURCES:
        return "link_only"
    from app.services.news.wire_line import single_dispatch

    if single_dispatch(row):
        return "wire_line"
    text = (row.full_content or "").strip()
    if not text:
        if meta.get("feed_only_reason"):
            return "feed_only"
        if row.ai_cleanup_status == "failed":
            return "fetch_failed"
        return "excerpt_only" if (row.body or getattr(row, "summary", None) or "").strip() else "title_only"
    if ranking_start(row.source, text):
        return "ranking_tail"
    reason = invalid_text(text)
    if reason:
        return reason
    if row.ai_cleanup_status == "failed":
        return "fetch_failed"
    if text == (row.title or "").strip():
        return "title_echo"
    if re.search(CONTINUATION, text) or _TRAILER.search(text) or (
        len((row.body or "").strip()) > len(text) and row.body.strip().startswith(text)
    ):
        return "truncated"
    if row.full_content_fetched_at and row.ai_cleanup_status == "cleaned":
        return "page" if len(text) >= 240 else "flash"
    extra = meta.get("extra")
    if row.source == "cls" and isinstance(extra, dict) and extra.get("cls_payload") in ("brief","uncertain"):
        return "excerpt_only"
    if row.source in {"cls", "wallstreetcn"} and (row.body or "").strip() == text:
        return "flash"
    if direct(row, text):
        return "source_text"
    return "unverified"


def stamp(row, stage, reason=None, candidate=None):
    """One compact record per article in the same transaction, with initial and latest failure."""
    meta = dict(row.engagement) if isinstance(row.engagement, dict) else {}
    prev = meta.get("reading_check") if stage != "ingest" else None
    prev = prev if isinstance(prev, dict) else {}
    code = reason or classify(row)
    text = (candidate if candidate is not None else row.full_content) or ""
    if code == "wire_line":
        text = row.title
    now = datetime.now(UTC).isoformat(timespec="seconds")
    result = {
        "v": VERSION,
        "stage": stage,
        "at": now,
        "result": code,
        "chars": len(text),
        "initial": prev.get("initial", code),
    }
    if translation_restriction(row):
        result["ai_restricted"] = True
    if text:
        result["sha256"] = hashlib.sha256(text.encode()).hexdigest()
    if code not in ("page", "source_text", "flash", "wire_line"):
        result.update(last_failure=code, failed_at=now)
    elif prev.get("last_failure"):
        result.update(last_failure=prev["last_failure"], failed_at=prev.get("failed_at"))
    info = getattr(row, "_reading_signals", None)
    if isinstance(info, dict) and stage == "fetch":
        result["signals"] = info
    if code in HELD and not (
        row.full_content and classify(row) in ("page", "source_text", "flash")
    ):
        meta["reading_hold"] = code
        meta.setdefault("feed_only_reason", code)
    row.engagement = {**meta, "reading_check": result}


# Observed 2026-12-31. Type alone never suppresses an ordinary wire with text.
VIP_TYPES = {"20013", "20015", "20021", "20022", "20023", "20026", "20091"}
HELD = {"paid_wall", "vip_preview", "notice_only", "access_notice", "forum_template"}


def preview(row):
    meta = row.engagement if isinstance(row.engagement, dict) else {}
    if row.source != "cls":
        return False
    extra = meta.get("extra")
    kind = str(extra.get("cls_type")) if isinstance(extra, dict) else ""
    return bool(
        (not (row.body or "").strip() and kind in VIP_TYPES)
        or "财联社VIP专栏产品" in (row.full_content or "")
        or "财联社VIP专栏产品" in (row.body or "")
    )


def admitted(a):
    """SQL predicate for discovery and research. The original ID remains directly accessible."""
    from sqlalchemy import case, false, func, or_

    # Classify legacy empty VIP cards without scanning article bodies.
    kind = a.engagement["extra"]["cls_type"].as_string()
    from sqlalchemy import String, cast

    is_preview = case(
        (a.source == "cls", (a.body.is_(None) & cast(kind, String).in_(sorted(VIP_TYPES)))),
        else_=false(),
    )
    return ~func.coalesce(
        or_(a.engagement["reading_hold"].as_string().is_not(None), is_preview), false()
    )


def page_signals(html, outcome, status):
    """Only retain structural counters and strong visible prompts, never cookies or HTML."""
    result = {"origin": outcome if isinstance(outcome, str) else "unknown"}
    if isinstance(status, int):
        result["http"] = status
    if not html or not isinstance(html, str):
        return result
    from bs4 import BeautifulSoup

    tree = BeautifulSoup(html[:400000], "html.parser")
    result["sample_clipped"] = len(html) > 400000
    scripts = tree.find_all("script", limit=200)
    result["scripts"] = len(scripts)
    # A JSON-LD key can refer to another story or a preview. Count the marker
    # only, never parse, retain or promote script contents as article text.
    result["ld_body_key"] = any(
        str(node.get("type", "")).split(";")[0].strip().lower() == "application/ld+json"
        and node.string is not None
        and re.search(r'"articleBody"\s*:', str(node.string)) is not None
        for node in scripts
    )
    for el in tree(
        ["script", "style", "template", "noscript", "svg", "head", "nav", "aside", "footer"]
    ):
        el.decompose()
    text = " ".join(tree.stripped_strings)
    result["visible_chars"] = len(text)
    result["paragraphs"] = min(len(tree.find_all("p")), 300)
    result["article_nodes"] = len(tree.find_all("article", limit=2))
    result["body_nodes"] = len(tree.find_all(attrs={"itemprop": "articleBody"}, limit=2))
    if re.search(
        r"单篇付费\s*[¥￥]?\s*\d{1,5}(?:\.\d+)?\s*元?\s*(?:可)?解锁全文|付费后(?:可)?阅读(?:全部|全文)",
        text,
    ):
        result["marker"] = "paid_wall"
    elif re.search(
        r"(?:订阅后|登录后)(?:才可|可)?阅读(?:全文|剩余)|subscribe to (?:continue reading|read the full)",
        text,
        re.I,
    ):
        result["marker"] = "access_notice"
    return result
