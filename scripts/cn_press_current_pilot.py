"""Offline checks on public local-paper samples. No crawler or content export."""

import argparse
import csv
import hashlib
import json
import re
from pathlib import Path

from bs4 import BeautifulSoup

CATALOG = Path(__file__).resolve().parents[1] / "docs/product/20261231-cn-media-candidates.csv"
DATE = "2027-01-01"
ZJ = "https://zjrb.zjol.com.cn/html/2027-01/01/content_3958968.htm?div=-1"
HZ = "https://hzdaily.hangzhou.com.cn/hzrb/2027/01/01/article_detail_1_20270101A0"
PAGES = {"zj": ZJ, "hz1": HZ + "14.html", "hz2": HZ + "210.html"}
PART = re.compile(r"(上接|下转|转至|接上)\s*第?\s*[A-Z0-9一二三四五六七八九十]+\s*[版页]")


def channels():
    with CATALOG.open(encoding="utf-8-sig") as f:
        return {
            row["母站"] + row["频道地区"]: row["站内导航原始地址"]
            for row in csv.DictReader(f)
            if (row["母站"], row["频道地区"]) in {("人民网", "北京"), ("新华网", "上海")}
        }


def check(sample: str, html: bytes) -> dict:
    """Return only metadata. Never merge two parts or infer rights or a posting time."""
    zj = sample == "zj"
    name = "浙江日报" if zj else "杭州日报"
    receipt = {"url": PAGES[sample], "paper": name, "status": "unverified"}
    if len(html) > 1_000_000:
        return receipt
    doc = BeautifulSoup(html.decode("utf-8", "replace"), "lxml")
    if not doc.title or name not in doc.title.get_text(strip=True):
        return receipt
    if zj:
        dates = doc.select('#ozoom input[sourceid^="浙江日报2027-01-01"]')
        headings = doc.select("h1.main-article-title")
        nodes = doc.select("#ozoom.main-article-con > founder-content")
    else:
        dates = [n for n in doc.select(".article-detail .head p") if n.get_text(strip=True) == DATE]
        headings = doc.select(".article-detail .head h1")
        nodes = doc.select(".article-detail > .content")
    if len(dates) != 1 or len(headings) != 1 or len(nodes) != 1:
        return receipt
    node = nodes[0]
    if any(
        n.has_attr("hidden") or n.has_attr("style") or n.get("aria-hidden") == "true"
        for n in [*node.parents, node, *node.find_all()]
    ) or any(n.name != "p" for n in node.find_all()):
        return receipt
    parts = [p.get_text(strip=True) for p in node.find_all("p", recursive=False)]
    text = "".join(parts)
    if (
        not text
        or text != node.get_text(strip=True)
        or re.search(r"�|付费|订阅后|登录后|会员专享", text)
    ):
        return receipt
    title = headings[0].get_text(strip=True)
    if not title:
        return receipt
    status = "unverified"
    if PART.search(text):
        status = "split"
    elif len(parts) >= 3 and len(text) >= 240 and text.endswith(("。", "！", "？")):
        status = "bounded"
    return dict(
        receipt,
        status=status,
        title=title,
        issue=DATE,
        paragraphs=len(parts),
        chars=len(text),
        own_dispatch=text.startswith("本报"),
        marks=PART.findall(text),
        text_sha256=hashlib.sha256(text.encode()).hexdigest(),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", choices=PAGES)
    parser.add_argument("--html", type=Path, help="Local UTF-8 HTML for the named sample")
    args = parser.parse_args()
    if bool(args.sample) != bool(args.html):
        parser.error("Provide both --sample and --html, or neither for the local inventory.")
    if args.sample:
        with args.html.open("rb") as f:
            out = check(args.sample, f.read(1_000_001))
    else:
        out = {"channels": channels(), "samples": PAGES}
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
