"""Narrow recovery of two public, directly returned news templates.

Use the visible page only. Metadata verifies identity; it never supplies prose.
"""

import re
from datetime import UTC, datetime

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from app.services.news.acceptance import CONTINUATION, notice_quote
from app.services.news.public_paragraphs import explicit_access_limit

SUPPORTED = {"jiemian", "global_donga"}
_DENY = re.compile(
    r"paywall|premium|members?[- ]only|subscribe to|sign in to|access denied|captcha|preview"
    r"|付费|解锁|登录后|阅读全文|点击展开|继续阅读|未完待续|有料|로그인 후|유료|회원 전용|더보기|계속 읽기"
    r"|미리보기|다음 페이지|계속 보기|가입 후|구독 후|noarchive|nosnippet|" + CONTINUATION,
    re.I,
)
_HIDDEN = re.compile(r"hidden|invisible|d-none|collapsed|truncated|blur|mask|sr-only", re.I)
_PAGE_LIMIT = re.compile(
    r"noarchive|nosnippet|paywall|"
    r"(?:news_view|article-content|main_view|article-main)[^{}]{0,65}\{[^{}]{0,180}"
    r"(?:display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0\b)",
    re.I,
)


def _visible(node: Tag) -> bool:
    return (
        node.name not in {"noscript", "template", "dialog", "details", "aside", "nav", "footer"}
        and not {"hidden", "style", "inert", "data-nosnippet"}.intersection(node.attrs)
        and node.get("aria-hidden", "").lower() != "true"
        and not _HIDDEN.search(" ".join(node.get("class", [])) + " " + node.get("id", ""))
    )


def _one(root: Tag, selector: str) -> Tag | None:
    matches = root.select(selector, limit=2)
    return matches[0] if len(matches) == 1 else None


def _flash(doc: Tag, row, published: datetime, candidate: str) -> str | None:
    match = re.fullmatch(r"https://www\.jiemian\.com/article/(\d+)\.html", row.url)
    view = _one(doc, "div.article-view")
    if not match or view is None or not 20 <= len(candidate) < 80:
        return None
    # RSS carries only a headline. Require an explicit newsflash page, the original
    # publication second, both action IDs, and exact agreement with the entire text.
    title = _one(doc, "head > title")
    when = _one(view, ".article-info [data-article-publish-time]")
    praise = _one(view, ".opt-praise[data-id]")
    collect = _one(view, ".opt-collect[data-id]")
    block = _one(view, ".article-main > div.article-content")
    if (
        not title
        or title.get_text(strip=True) != row.title + "|界面新闻 · 快讯"
        or not when
        or when["data-article-publish-time"] != str(int(published.timestamp()))
        or not praise
        or not collect
        or praise is collect
        or not praise["data-id"] == collect["data-id"] == match[1]
        or not block
        or any(not _visible(node) for node in (*block.parents, block, *block.find_all(True)))
        or _DENY.search(str(view))
    ):
        return None
    p = _one(block, "p")
    end = _one(block, "div.newsflash-company")
    if (
        not p
        or not end
        or p.parent is not block
        or p.find_next_sibling() is not end
        or end.get_text(strip=True)
        or end.find(True)
        or block.find_all(True, recursive=False) != [p, end]
        or any(node.name != "span" for node in p.find_all(True))
        or block.get_text(strip=True) != candidate
        or p.get_text(strip=True) != candidate
        or not re.search(r"[。！？](?:（[^（）]{1,24}）)?$", candidate)
        or candidate == row.title
        or "…" in candidate
        or "..." in candidate
        or any(ref and ref.strip() != candidate for ref in (row.body, row.summary))
    ):
        return None
    return candidate


def _donga(doc: Tag, row, published: datetime) -> str | None:
    if not re.fullmatch(r"https://www\.donga\.com/news/[A-Za-z]+/article/all/\d{8}/\d+/1", row.url):
        return None
    canonical = _one(doc, 'head > link[rel="canonical"]')
    when = _one(doc, 'head meta[property="article:published_time"]')
    try:
        if not when or datetime.fromisoformat(when.get("content", "")) != published:
            return None
    except (ValueError, OverflowError):
        return None
    block = _one(doc, "main#contents .view_body .main_view > section.news_view")
    if (
        not canonical
        or canonical.get("href") != row.url
        or not block
        or any(not _visible(node) for node in (*block.parents, block))
        or _DENY.search(str(block))
    ):
        return None
    end = block.find_next_sibling()
    if (
        not end
        or "article_end" not in end.get("class", [])
        or end.get_text(strip=True)
        or end.find(True)
        or (isinstance(block.next_sibling, NavigableString) and block.next_sibling.strip())
    ):
        return None

    # The prose consists of bare text nodes separated by BRs. Trafilatura
    # sometimes returns only the share button. Reject unrecognised markup rather
    # than silently dropping a table, continuation, quotation or correction.
    parts = []
    subtitle = ""
    for node in block.children:
        if isinstance(node, Comment):
            continue
        if isinstance(node, NavigableString):
            if node.strip():
                parts.append(node.strip())
            continue
        classes = node.get("class", [])
        if node.name == "br":
            continue
        if (
            node.name == "h2"
            and classes == ["sub_tit"]
            and not parts
            and not subtitle
            and _visible(node)
            and not node.find(True)
        ):
            subtitle = node.get_text(strip=True)
        elif (
            node.name == "figure"
            and "img_cont" in classes
            and node.find("img")
            and all(tag.name in {"div", "img", "figcaption"} for tag in node.find_all(True))
            and node.find("figcaption")
            and node.get_text(strip=True) == node.find("figcaption").get_text(strip=True)
        ) or (
            node.name == "div"
            and not node.get_text(strip=True)
            and all(tag.name in {"div", "script"} for tag in node.find_all(True))
            and any(re.fullmatch(r"view_(?:m_)?ad\w+|a1", name) for name in classes)
        ):
            continue
        else:
            return None
    if (
        not 4 <= len(parts) <= 120
        or not re.fullmatch(
            r"(?:\([^()\n]{1,24}=(?:뉴스1|뉴시스)\)|\[[^\[\]\n]{1,24}=(?:뉴스1|뉴시스)\])",
            parts[-1],
        )
        or not re.search(r"[.!?][”’]?$", parts[-2])
        or any(re.search(r"(?:\.\.\.|…)$", part) for part in parts[:-1])
    ):
        return None
    text = "\n\n".join(parts)
    lead = "".join((row.body or "").split()).rstrip(".…")
    if len(lead) < 80 or len(text) < 240 or not "".join(text.split()).startswith(lead):
        return None
    return f"{subtitle}\n\n{text}" if subtitle else text


def public_section(html: str, row, candidate: str, limit: int) -> str | None:
    if (
        row.source not in SUPPORTED
        or not row.published_at
        or len(html) > 400_000
        or "</html>" not in html.lower()
        or explicit_access_limit(html)
        or _PAGE_LIMIT.search(html)
    ):
        return None
    doc = BeautifulSoup(html, "html.parser")
    h1 = _one(doc, "h1")
    if (
        not h1
        or h1.find(True)
        or any(not _visible(node) for node in (*h1.parents, h1))
        or h1.get_text(strip=True) != row.title
        or doc.select_one('[rel~="next"], [rel~="prev"]')
        or len(doc.find_all(True, limit=6001)) > 6000
    ):
        return None
    published = row.published_at
    if published.tzinfo is None:
        published = published.replace(tzinfo=UTC)
    if row.source == "jiemian":
        text = _flash(doc, row, published, candidate)
    else:
        text = _donga(doc, row, published)
    if not text or len(text) > limit or notice_quote(text):
        return None
    return text
