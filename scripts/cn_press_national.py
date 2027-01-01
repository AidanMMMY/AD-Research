"""Offline audit of approved newspaper HTML. No downloads or text export."""

import argparse
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

from bs4 import BeautifulSoup, Comment

PAPERS = {
    "paper.people.com.cn/rmrb/pc": "人民日报",
    "paper.people.com.cn/zgnyb/pc": "中国能源报",
    "paper.people.com.cn/zgcsb/pc": "中国城市报",
    "epaper.gmw.cn/gmrb/html": "光明日报",
}
LIMIT = 512_000


def digest(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def check(url: str, html: bytes) -> dict:
    row = {"status": "hold", "analysis_allowed": False, "rights": "not_confirmed"}
    match = re.fullmatch(r"https://([^?#]+)/content/(\d{6}/\d{2})/content_\d+\.html", url)
    if not match or match[1] not in PAPERS:
        return dict(row, reason="unrecognized_edition")
    paper = PAPERS[match[1]]
    row.update(url=url, carrier=paper)
    if len(html) > LIMIT:
        return dict(row, reason="size_limit")
    try:
        day = datetime.strptime(match[2], "%Y%m/%d").date()
        doc = BeautifulSoup(html.decode("utf-8-sig"), "lxml")
    except ValueError:
        return dict(row, reason="date_or_encoding")
    gm = paper == "光明日报"
    nodes = doc.select(".m-article-main" if gm else ".article > #ozoom")
    stamps = doc.select(".mob-version" if gm else ".article > .sec .date")
    if len(nodes) != 1 or len(stamps) != 1 or not doc.title or not doc.title.get_text(strip=True):
        return dict(row, reason="template")
    stamp = re.sub(r"\s", "", stamps[0].get_text())
    edition = re.fullmatch(rf"《{paper}》（{day:%Y年%m月%d日}第?(\d+)版）", stamp)
    if not edition:
        return dict(row, reason="edition_conflict")
    meta = doc.select_one('meta[name="publishdate"]')
    row.update(
        issue_date=day.isoformat(),
        available_at=None,
        page=edition[1],
        meta_conflict=bool(meta and meta.get("content") != day.isoformat()),
    )
    body = nodes[0]
    bounds = [
        n.strip()
        for n in body.children
        if isinstance(n, Comment) and n.strip() in {"enpcontent", "/enpcontent"}
    ]
    if bounds != ["enpcontent", "/enpcontent"]:
        return dict(row, reason="boundary_missing")
    start, end = [n for n in body.children if isinstance(n, Comment) and n.strip() in bounds]
    if start.find_previous_sibling() or end.find_next_sibling():
        return dict(row, reason="boundary_mismatch")
    if body.select_one("script,iframe,[hidden],[aria-hidden=true]") or any(
        re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", n.get("style", ""), re.I)
        for n in [body, *body.parents, *body.select("[style]")]
    ):
        return dict(row, reason="visibility")
    paragraphs = [p.get_text(strip=True) for p in body.select("p") if p.get_text(strip=True)]
    text = "\n".join(paragraphs)
    if len(paragraphs) < 3 or len(text) < 240:
        return dict(row, reason="thin")
    row.update(
        paragraphs=len(paragraphs),
        chars=len(text),
        first_sha256=digest(paragraphs[0]),
        last_sha256=digest(paragraphs[-1]),
        text_sha256=digest(text),
        byline=bool(doc.select_one(".mob-author").get_text(strip=True))
        if gm and doc.select_one(".mob-author")
        else bool(stamps[0].parent.get_text(strip=True).split("《")[0]),
        xinhua_wire=bool(re.search(r"新华社[^。\n]{1,24}日电", text)),
    )
    if re.search(r"下转|上接第|付费阅读|订阅后|解锁全文|未完待续|展开全文|阅读全文", text):
        return dict(row, reason="partial")
    tail = paragraphs[-1]
    if gm and re.fullmatch(r"（作者：[^（）]{1,80}）", tail):
        tail = paragraphs[-2]
    if not re.search(r"[。！？][”’」）】]*$", tail):
        return dict(row, reason="open_end")
    if body.select_one("img,table,video,audio") or doc.select_one(".article > .attachment img"):
        return dict(row, reason="visual_review")
    if any(n.name not in {"p", "strong", "span"} for n in body.select("*")):
        return dict(row, reason="unexpected_markup")
    return dict(row, status="text_candidate", reason="manual_review")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("html", type=Path)
    args = parser.parse_args()
    with args.html.open("rb") as stream:
        print(json.dumps(check(args.url, stream.read(LIMIT + 1)), ensure_ascii=False))
