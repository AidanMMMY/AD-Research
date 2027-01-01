"""Strict continuation matching for the Hangzhou Daily A section.

Only a bounded issue index and its explicit HTML links are read. Text remains
in the caller's memory. A structural match does not grant publication rights.
"""

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from bs4 import BeautifulSoup

ROOT = "https://hzdaily.hangzhou.com.cn/hzrb/"
MAX_PARTS = 4
MAX_BYTES = 1_000_000
MAX_PARAGRAPHS = 256
_MARK = re.compile(r"[（(](上接|下转)\s*第?\s*A?([0-9]{1,2})\s*版[）)]")
_UNKNOWN = re.compile(r"上接|下转|转至|接上|转第|下接|下续|未完待续|接第|续见|另见第")
_FORBIDDEN = re.compile(r"付费|订阅后|登录后|会员专享|未经授权|禁止转载|禁止抓取|�")


class Hold(ValueError):
    """Fail closed, with a bounded reason code and no excerpt or URL."""


def _require(condition, reason):
    if not condition:
        raise Hold(reason)


def _one(nodes, reason):
    _require(len(nodes) == 1, reason)
    return nodes[0]


@dataclass(frozen=True)
class Paragraph:
    text: str = field(repr=False)
    # Edition and 1-based paragraph number in the original article.
    origins: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class Joined:
    index: str
    issue: str
    sections: tuple[dict, ...]
    paragraphs: tuple[Paragraph, ...] = field(repr=False)

    def metadata(self):
        text = "".join(p.text for p in self.paragraphs)
        return {
            "status": "joined_for_review",
            "paper": "杭州日报",
            "issue": self.issue,
            "index": self.index,
            "sections": self.sections,
            "paragraphs": len(self.paragraphs),
            "chars": len(text),
            "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "origins": [p.origins for p in self.paragraphs],
        }


def _document(raw):
    _require(0 < len(raw) <= MAX_BYTES, "size")
    doc = BeautifulSoup(raw.decode("utf-8", "replace"), "lxml")
    _require(not doc.find("base") and not _FORBIDDEN.search(doc.get_text()), "restricted")
    for rule in doc.select("meta[name]"):
        if rule["name"].lower() == "robots":
            _require(rule.get("content", "").lower() in {"all", "index,follow"}, "restricted")
    return doc


def _paragraphs(doc, title, number, previous):
    node = _one(doc.select(".article-detail > .content"), "content")
    _require(
        not any(
            tag.has_attr("hidden") or tag.has_attr("style") or tag.get("aria-hidden") == "true"
            for tag in [*node.parents, node, *node.find_all()]
        )
        and all(tag.name == "p" for tag in node.find_all()),
        "unsupported_layout",
    )
    raw = [p.get_text(strip=True) for p in node.find_all("p", recursive=False)]
    _require(len(raw) <= MAX_PARAGRAPHS, "too_many_paragraphs")
    text = "".join(raw)
    _require(text and text == node.get_text(strip=True), "content")
    # A repeated running title may precede the backlink, but headings
    # embedded in a normal paragraph must not be removed.
    content = list(enumerate(raw, 1))
    start = next((i for i, line in content if line and line != title), len(raw) + 1)
    content = content[start - 1 :]
    marked = "".join(line for _, line in content)
    markers = list(_MARK.finditer(marked))
    _require(len(markers) == sum(len(_MARK.findall(line)) for _, line in content), "broken_marker")
    before = [m for m in markers if m[1] == "上接"]
    after = [m for m in markers if m[1] == "下转"]
    _require(len(before) == int(previous is not None) and len(after) <= 1, "direction")
    if before:
        _require(before[0].start() == 0 and int(before[0][2]) == previous, "backlink")
    onward = None
    if after:
        onward = int(after[0][2])
        _require(after[0].end() == len(marked) and onward > number, "forward")
    result = []
    for pos, raw_line in content:
        line = _MARK.sub("", raw_line).strip()
        _require(not _UNKNOWN.search(line), "unknown_marker")
        if line and (result or line != title):
            result.append(Paragraph(line, ((number, pos),)))
    _require(result, "empty_part")
    _require(not result[-1].text.endswith(("...", "…", "展开剩余", "阅读全文")), "truncated")
    return (
        result,
        onward,
        {
            "edition": number,
            "next": onward,
            "previous": previous,
            "source_paragraphs": len(raw),
            "source_chars": len(text),
            "source_sha256": hashlib.sha256(text.encode()).hexdigest(),
        },
    )


def _append(lines, incoming):
    # Only an exact contiguous seam may overlap. Retain both source positions.
    for size in range(min(len(lines), len(incoming)), 0, -1):
        if [p.text for p in lines[-size:]] == [p.text for p in incoming[:size]]:
            _require(size < len(incoming), "repeated_page")
            for j in range(size):
                left = lines[j - size]
                lines[j - size] = Paragraph(left.text, left.origins + incoming[j].origins)
            lines.extend(incoming[size:])
            return
    lines.extend(incoming)


def join_issue(
    issue: date,
    title: str,
    first: int,
    read: Callable[[str], bytes],
    *,
    allow_standalone: bool = False,
) -> Joined:
    """Resolve one named article via an authorized read callback, never guessing URLs."""
    _require(title and title == title.strip() and 1 <= first <= 99, "input")
    prefix = f"{ROOT}{issue:%Y/%m/%d}/"
    day = issue.strftime("%Y%m%d")
    index = f"page_list_{day}.html"
    catalog = _document(read(prefix + index))
    pages = {}
    navigation = _one(catalog.select(".pages-list"), "navigation")
    for tag in navigation.select("li > a:not(.btn-pdf)"):
        label = tag.get_text(strip=True)
        match = re.match(r"第A([0-9]{2})版：", label)
        _require(match and tag.get("title") == label, "index")
        number = int(match[1])
        _require(number == len(pages) + 1, "ambiguous_page")
        link = tag.get("href")
        _require(link == f"page_detail_1_{day}A{number:02d}.html", "page_link")
        pages[number] = link
    lines, sections = [], []
    previous, number = None, first
    while number is not None:
        _require(len(sections) < MAX_PARTS, "limit")
        _require(number in pages, "missing_page")
        code = f"{day}A{number:02d}"
        page = prefix + pages[number]
        view = _document(read(page))
        _require(
            view.title and view.title.get_text(strip=True).endswith(f"_{issue}_杭州日报"), "issue"
        )
        listing = f"article_list_1_{code}.html"
        frames = [tag["src"] for tag in view.select("iframe[src]")]
        _require(
            frames.count(index) == 1 and [f for f in frames if "article_list" in f] == [listing],
            "listing",
        )
        directory = _document(read(prefix + listing))
        heading = _one(directory.select(".page-list-box .page-title"), "edition")
        _require(heading.get_text(strip=True).startswith(f"第A{number:02d}版："), "edition")
        links = [
            a for a in directory.select(".page-list > li > a") if a.get_text(strip=True) == title
        ]
        article = _one(links, "missing_or_ambiguous_article").get("href", "")
        _require(
            re.fullmatch(rf"article_detail_1_{code}[0-9]{{1,5}}\.html", article), "article_link"
        )
        doc = _document(read(prefix + article))
        _require(doc.title and doc.title.get_text(strip=True) == title + "_杭州日报", "paper")
        heading = _one(doc.select(".article-detail .head h1"), "title")
        _require(heading.get_text(strip=True) == title, "title")
        dates = [p.get_text(strip=True) for p in doc.select(".article-detail .head p")]
        _require([d for d in dates if d] == [issue.isoformat()], "date")
        frames = [tag["src"] for tag in doc.select("iframe[src]")]
        _require([f for f in frames if "article_list" in f] == [listing], "article_edition")
        part, onward, meta = _paragraphs(doc, title, number, previous)
        _append(lines, part)
        sections.append(dict(meta, page=page, listing=prefix + listing, article=prefix + article))
        previous, number = number, onward
    _require(allow_standalone or len(sections) >= 2, "not_split")
    _require(
        sum(len(p.text) for p in lines) >= 240 and lines[-1].text.endswith(("。", "！", "？")),
        "truncated",
    )
    return Joined(prefix + index, issue.isoformat(), tuple(sections), tuple(lines))
