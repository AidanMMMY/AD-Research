"""Second local pass over a single public, directly returned HTML document.

Use structured metadata only for identity/access checks. Never extract text from
metadata, scripts, a sibling story or a disjoint selection of visible fragments.
"""

import re
from datetime import UTC, datetime
from urllib.parse import urlsplit

from lxml import etree

from app.services.news.acceptance import invalid_text, notice_quote

_PRIVATE = re.compile(
    r"""["']isAccessibleForFree["']\s*:\s*["']?false\b"""
    r"""|<meta\s+(?=[^>]{0,300}\bitemprop\s*=\s*["']?isAccessibleForFree\b)"""
    r"""[^>]{0,300}\bcontent\s*=\s*["']?false\b""",
    re.I,
)
_RESTRICTED = re.compile(
    r"login|log\s*in\b|sign\s*in\b|subscribe|subscription|premium\b|paywall|members?[- ]only"
    r"|captcha|access denied|noarchive|nosnippet|data-nosnippet|register to|read more|continue reading"
    r"|会员|付费|订阅|登录|展开全文|阅读全文|有料|会員|ログイン|続きを読む|次ページ"
    r"|구독|로그인|회원|유료|더보기|\.\.\.|…|(?:^|\W)preview\b",
    re.I,
)
_HIDDEN = re.compile(
    r"hidden|invisible|d-none|sr-only|screen-reader|collapsed|truncated|blur", re.I
)


def explicit_access_limit(html: str) -> bool:
    """Fail closed on an explicit publisher restriction; never use its text."""
    return bool(_PRIVATE.search(html, 0, 400_000))


def _visible(node) -> bool:
    return (
        node.tag not in {"noscript", "template", "dialog", "details", "aside", "nav", "footer"}
        and not {"hidden", "style", "inert", "data-nosnippet"}.intersection(node.attrib)
        and node.get("aria-hidden", "").strip().lower() != "true"
        and not _HIDDEN.search(node.get("class", "") + " " + node.get("id", ""))
    )


def visible_paragraphs(html: str, article, limit: int) -> tuple[str, str | None]:
    """Recover only a delimited, visibly printed article with matching feed lead."""
    if len(html) > 400_000 or not html.rstrip().lower().endswith("</html>"):
        return "incomplete", None
    if "isaccessibleforfree" not in html.lower():
        return "no_public_marker", None
    if explicit_access_limit(html) or _RESTRICTED.search(html):
        return "restricted", None
    doc = etree.fromstring(
        html.encode("utf-8"),
        etree.HTMLParser(encoding="utf-8", no_network=True, remove_comments=True, huge_tree=False),
    )
    if doc is None or sum(1 for _ in doc.iter()) > 6_000:
        return "size", None
    entries = doc.findall(".//article")
    if len(entries) != 1 or any(
        set(node.get("rel").lower().split()) & {"next", "prev"}
        for node in doc.iterfind(".//*[@rel]")
    ):
        return "ambiguous", None
    if any(
        re.search(
            r"display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0\b", style.text or "", re.I
        )
        for style in doc.iter("style")
    ):
        return "hidden", None
    entry = entries[0]
    free = entry.findall(".//meta[@itemprop='isAccessibleForFree']")
    if len(free) != 1 or free[0].get("content", "").strip().lower() != "true":
        return "no_public_marker", None
    links = doc.findall("./head/link[@rel='canonical']")
    times = doc.findall("./head/meta[@property='article:published_time']")
    titles = entry.findall(".//h1")
    if (
        len(links) != 1
        or links[0].get("href") != article.url
        or urlsplit(article.url).scheme not in {"http", "https"}
        or len(times) != 1
        or not article.published_at
        or len(titles) != 1
        or len(titles[0])
        or (titles[0].text or "").split() != (article.title or "").split()
    ):
        return "identity", None
    try:
        published = datetime.fromisoformat(times[0].get("content", ""))
        expected = article.published_at
        if expected.tzinfo is None:
            expected = expected.replace(tzinfo=UTC)
        if published.tzinfo is None or published.astimezone(UTC) != expected:
            return "identity", None
    except (ValueError, OverflowError):
        return "identity", None

    # Read all prose in document order, or nothing. An omitted table, sidebar,
    # caption or continuation can change the claim at the end of a story.
    if any(not _visible(node) for node in (*entry.iterancestors(), *entry.iter())):
        return "hidden", None
    if any(
        n.tag not in {"article", "meta", "h1", "p", "section", "div", "time"} for n in entry.iter()
    ):
        return "mixed", None
    if any(
        (node.tail or "").strip()
        or (node.tag not in {"h1", "p", "time"} and (node.text or "").strip())
        for node in entry.iter()
    ):
        return "mixed", None
    paragraphs = entry.findall(".//p")
    if not 3 <= len(paragraphs) <= 100 or any(len(p) for p in paragraphs):
        return "structure", None
    parts = [" ".join((p.text or "").split()) for p in paragraphs]
    if any(
        len(part) < 40
        or notice_quote(part)
        or invalid_text(part)
        or _RESTRICTED.search(part)
        or not re.search(r"""[.!?。！？]["'’”）)]?$""", part)
        for part in parts
    ):
        return "incomplete", None
    text = "\n\n".join(parts)
    if not 240 <= len(text) <= limit:
        return "size", None
    lead = " ".join((article.body or article.summary or "").split()).rstrip(".… ")
    if len(lead) < 40 or not parts[0].startswith(lead):
        return "lead_mismatch", None
    return "matched", text
