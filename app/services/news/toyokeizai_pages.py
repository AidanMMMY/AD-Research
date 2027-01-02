"""Offline-only validator for an explicitly linked Toyo Keizai article.

No network, persistence, scheduler, script execution, or model calls. A caller
must provide anonymous, direct public snapshots. A next URL is returned only
if explicitly printed on a verified page. An incomplete chain has no text.
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import parse_qsl, urlsplit

from bs4 import BeautifulSoup, Comment, NavigableString

from app.services.news.acceptance import notice_quote
from app.services.news.public_paragraphs import explicit_access_limit
from app.services.news.publisher_sections import _one, _visible

_ORIGIN = "https://toyokeizai.net"
_RESTRICTED = re.compile(
    r"会員|購読|有料|ログイン|登録して|残り\s*\d+\s*文字|無料登録|限定公開|転載禁止|無断転載|"
    r"paywall|captcha|members.only|sign in to|subscribe to|access denied",
    re.I,
)


@dataclass(frozen=True)
class Snapshot:
    url: str
    html: str
    status: int
    media: str
    redirected: bool


@dataclass(frozen=True)
class Review:
    state: str
    next_url: str | None = None
    text: str | None = None
    pages: int = 0


class _Rejected(Exception):
    """Only bounded, non-content failure codes."""


def _reject_if(condition, reason):
    if condition:
        raise _Rejected(reason)


def _document(page, expected, canonical, when):
    _reject_if(
        page.url != expected
        or page.redirected
        or page.status != 200
        or page.media != "text/html"
        or len(page.html) > 400000
        or not page.html.rstrip().lower().endswith("</html>"),
        "response",
    )
    _reject_if(
        explicit_access_limit(page.html)
        or re.search(
            r"paywall|nosnippet|noarchive|article-body[^{}]{0,40}\{[^{}]{0,120}(?:display\s*:\s*none|visibility\s*:\s*hidden)",
            page.html,
            re.I,
        ),
        "restricted",
    )
    doc = BeautifulSoup(page.html, "html.parser")
    link = _one(doc, 'link[rel="canonical"]')
    article = _one(doc, "main.l-main > article.l-article")
    heading = _one(doc, "h1.article-heading__ttl")
    title = _one(doc, "title")
    published = _one(doc, 'meta[property="article:published_time"]')
    modified = _one(doc, 'meta[property="article:modified_time"]')
    visible = _one(doc, "time.article-heading__date")
    _reject_if(
        not link
        or link.get("href") != canonical
        or not article
        or not heading
        or not title
        or not published
        or not modified
        or not visible
        or any(not _visible(n) for n in (*heading.parents, heading))
        or any(
            datetime.fromisoformat(t) != when
            for t in (
                published.get("content", ""),
                modified.get("content", ""),
                visible.get("datetime", ""),
            )
        ),
        "identity",
    )
    return article, heading.get_text(strip=True), title.get_text(strip=True)


def _read(row, pages, budget):
    u = urlsplit(row.url)
    _reject_if(
        row.source != "zhm_toyokeizai"
        or u.scheme != "https"
        or u.netloc != "toyokeizai.net"
        or u.fragment
        or not re.fullmatch(r"/articles/-/[0-9]+", u.path)
        or any(
            k not in {"utm_source", "utm_medium", "utm_campaign"}
            for k, v in parse_qsl(u.query, keep_blank_values=True, strict_parsing=True)
        )
        or not row.published_at
        or not row.body,
        "source",
    )
    _reject_if(not pages or not 2 <= budget <= 4 or len(pages) > budget, "budget")
    when = row.published_at
    if not when.tzinfo:
        when = when.replace(tzinfo=UTC)
    article, heading, title = _document(pages[0], row.url, _ORIGIN + u.path, when)
    summary = _one(article, "p.m-summary__txt > a")
    button = _one(article, "a.c-btn.--read.--main")
    lead = "".join(row.body.split()).rstrip(".…")
    _reject_if(
        not summary
        or not button
        or title != row.title
        or not heading
        or not title.startswith(heading)
        or not article.select_one(".article-heading__main.--summary")
        or button.get_text(strip=True) != "続きを読む"
        or summary.get("href") != button.get("href")
        or button.get("href") != u.path + "?display=b"
        or len(lead) < 80
        or not "".join(summary.get_text().split()).startswith(lead)
        or any(not _visible(x) for n in (summary, button) for x in (*n.parents, n))
        or _RESTRICTED.search(article.get_text(strip=True)),
        "summary",
    )
    target = _ORIGIN + button["href"]
    parts = []
    total = None
    contents = []
    for number, page in enumerate(pages[1:], 1):
        a, h, t = _document(page, target, target, when)
        body = _one(a, "div.article-body")
        _reject_if(
            h != heading or not t.startswith(heading) or (number == 1 and t != title) or not body,
            "identity",
        )
        _reject_if(
            _RESTRICTED.search(body.get_text(strip=True))
            or any(not _visible(n) for n in (*body.parents, body)),
            "restricted",
        )
        markers = body.select(".page-divide")
        if total is None:
            total = len(markers)
            _reject_if(total + 1 > budget, "budget")
            index = body.select(".article-index__link")
            contents = [node.get_text(strip=True) for node in index]
            _reject_if(
                not total
                or len(index) != total
                or any(
                    node.get("href")
                    != ("" if i == 1 else f"?page={i}") + f"#toc{i}-{u.path.split('/')[-1]}"
                    for i, node in enumerate(index, 1)
                ),
                "index",
            )
        _reject_if(
            number > total
            or len(markers) != total
            or any(
                mark.get("id") != f"page-number-{i}"
                or mark.get_text(strip=True) != f"{i}/{total} PAGES"
                for i, mark in enumerate(markers, 1)
            ),
            "order",
        )
        parts.extend(_prose(body, number, contents[number - 1], u.path.split("/")[-1]))
        links = body.select("a.lead-heading__link")
        if number == total:
            _reject_if(links or len(pages) != total + 1, "order")
            text = "\n\n".join(parts)
            _reject_if(not 240 <= len(text) < 10000 or notice_quote(text), "quality")
            return Review("complete", text=text, pages=total)
        _reject_if(
            len(links) != 1
            or links[0].get("href") != f"{u.path}?page={number+1}"
            or not links[0].get_text(strip=True).startswith("次ページ")
            or any(not _visible(n) for n in (*links[0].parents, links[0])),
            "continuation",
        )
        target = _ORIGIN + links[0]["href"]
    return Review("incomplete", next_url=target, pages=total or 0)


def _prose(body, number, index_title, story):
    blocks = []
    current = 0
    heading = False
    closed = False
    for node in body.children:
        if isinstance(node, Comment):
            continue
        if isinstance(node, NavigableString):
            _reject_if(node.strip(), "structure")
            continue
        classes = node.get("class", [])
        text = node.get_text(strip=True)
        if "page-divide" in classes:
            current += 1
            continue
        if (
            node.name == "div"
            and not text
            and (
                node.get("id") == "gtm_end_of_article"
                or set(classes) & {"pagemark", "c-g-a", "c-g-a-wrap"}
            )
        ):
            continue
        _reject_if(current != number or closed, "order")
        if node.name == "div" and "article-index" in classes and number == 1 and not blocks:
            continue
        if (
            node.name == "div"
            and "lead-heading" in classes
            and node.select_one("a.lead-heading__link")
        ):
            closed = True
            continue
        if (
            node.name == "div"
            and "figure-right" in classes
            and node.select_one("img.cover")
            and node.select_one(".caption")
            and not node.find(["p", "table"])
        ):
            continue
        intro = node.name == "div" and "article-box-blue" in classes and number == 1
        _reject_if(
            (not intro and node.name not in {"p", "h2"})
            or not text
            or not _visible(node)
            or any(
                n.name not in ({"a", "strong"} if intro else {"strong"}) or not _visible(n)
                for n in node.find_all(True)
            ),
            "structure",
        )
        if node.name == "h2":
            _reject_if(
                heading or text != index_title or node.get("id") != f"toc{number}-{story}",
                "heading",
            )
            heading = True
        blocks.append(node.get_text().strip())
    _reject_if(
        not heading
        or len(blocks) < 3
        or not re.search(r"[。！？）」』]$", blocks[-1])
        or not _one(body, "#gtm_end_of_article"),
        "structure",
    )
    return blocks


def inspect_chain(row, pages: list[Snapshot], *, budget: int) -> Review:
    """Validate provided snapshots, including the summary, without following links."""
    try:
        return _read(row, pages, budget)
    except _Rejected as exc:
        return Review(str(exc))
    except (TypeError, ValueError, OverflowError, RecursionError, AttributeError):
        return Review("malformed")
