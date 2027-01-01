"""One public print issue, one title, metadata only. Network requires --online."""

import argparse
import hashlib
import json
import re
import time
from datetime import date
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

from app.services.news.print_continuation import MAX_BYTES, ROOT, Hold
from scripts.cn_press_join import review

PAPERS = {
    "hn": (
        "湖南日报",
        "https://epaper.voc.com.cn/hnrb/html/",
        "2026-12-31",
        201,
        "新年戏曲晚会在京举行",
    ),
    "nb": (
        "宁波日报",
        "https://daily.cnnb.com.cn/nbrb/html/",
        "2023-12-24",
        3,
        "宁波如何推动制造业数字化转型升级",
    ),
    "xs": (
        "萧山日报",
        "https://xsrb.xsnet.cn/html/",
        "2026-02-25",
        79494,
        "游客超300万人次   萧山文旅活力开场",
    ),
    "hz": ("杭州日报", ROOT, "2027-01-01", 1, "杭州市“桂宝公益伞联盟”成立"),
}
UA = "AlloyResearch-SourceReview/1.0 (+https://www.alloyresearch.net)"


def require(ok, reason):
    if not ok:
        raise Hold(reason)


def reader(base):
    """One paced, bounded review. No cookies, credentials, redirects or arbitrary URLs."""
    robots = None
    count = 0
    next_at = 0.0

    def get(url, policy=False):
        nonlocal count, next_at
        require(count < 14, "limit")
        count += 1
        time.sleep(max(0, next_at - time.monotonic()))
        next_at = time.monotonic() + 5
        with requests.Session() as session:
            session.trust_env = False
            with session.get(
                url, headers={"User-Agent": UA}, timeout=(4, 8), stream=True, allow_redirects=False
            ) as r:
                if policy and r.status_code in (404, 410):
                    return b""
                require(r.status_code == 200, f"http_{r.status_code}")
                require(not r.headers.get("X-Robots-Tag"), "restricted")
                require(
                    r.headers.get("Content-Type", "").lower().split(";")[0].strip()
                    == ("text/plain" if policy else "text/html"),
                    "mime",
                )
                raw = bytearray()
                for data in r.iter_content(8192):
                    raw.extend(data)
                    require(len(raw) <= MAX_BYTES, "size")
                return bytes(raw)

    def read(url):
        nonlocal robots, next_at
        require(
            url.startswith(base)
            and re.fullmatch(r"[a-zA-Z0-9_]+\.html?(?:\?div=-1)?", url[len(base) :]),
            "off_issue",
        )
        if robots is None:
            raw = get(f"https://{urlsplit(base).netloc}/robots.txt", True)
            robots = RobotFileParser()
            robots.parse(raw.decode("utf-8-sig").splitlines())
            require(
                not robots.request_rate(UA) and (robots.crawl_delay(UA) or 0) <= 5, "crawl_policy"
            )
        require(robots.can_fetch(UA, url), "robots")
        return get(url)

    return read


def compact(text):
    return "".join(text.split())


def document(raw, name, issue):
    require(0 < len(raw) <= MAX_BYTES, "size")
    doc = BeautifulSoup(raw.decode("utf8", "replace"), "lxml")
    text = doc.get_text(strip=True)
    require(
        not doc.find("base")
        and not doc.select("meta[name=robots i]")
        and not re.search(r"�|禁止抓取|付费阅读|登录后阅读|会员专享|超出浏览|不在可供浏览", text),
        "restricted",
    )
    require(
        doc.title and name in doc.title.text and issue.strftime("%Y年%m月%d日") in text, "issue"
    )
    return doc


def probe(key, issue, edition, title, read=None):
    name, root, *_ = PAPERS[key]
    hz = key == "hz"
    base = root + issue.strftime("%Y/%m/%d/" if hz else "%Y-%m/%d/")
    read = read or reader(base)
    receipt = {"paper": name, "issue": issue.isoformat(), "status": "isolated"}
    try:
        require(0 < edition <= 99999999 and compact(title), "selection")
        if hz:
            return review(issue, title, edition, read)
        node = f"node_{edition}.htm"
        receipt["index"] = base + node
        index = document(read(base + node), name, issue)
        shape = rf"content_{edition}_[0-9]+\.htm" if key == "xs" else r"content_[0-9]+\.htm\?div=-1"
        choices = {
            a["href"] for a in index.select("a[href]") if compact(a.get_text()) == compact(title)
        }
        require(len(choices) == 1, "ambiguous_or_missing")
        href = choices.pop()
        require(re.fullmatch(shape, href), "unexpected_link")
        url = base + href
        receipt["url"] = url
        doc = document(read(url), name, issue)
        require(doc.find("a", href=node), "edition")
        headings = doc.select("p.title1" if key == "nb" else "title")
        require(
            len(headings) == 1
            and compact(title)
            == compact(headings[0].text.split("-----")[0].removeprefix(name + "数字报-")),
            "title",
        )
        nodes = doc.select(
            {
                "nb": "#ozoom > table.content_tt td.content_tt",
                "xs": "#ozoom > founder-content",
                "hn": "#ozoom",
            }[key]
        )
        require(len(nodes) == 1 and len(doc.select("#ozoom")) == 1, "body")
        body = nodes[0]
        ps = body.find_all("p", recursive=False)
        require(
            not any(
                n.has_attr("hidden")
                or n.get("aria-hidden") == "true"
                or re.search(
                    r"display|visibility|opacity|clip|line-clamp", n.get("style", ""), re.I
                )
                for n in [*body.parents, body, *ps]
            ),
            "hidden",
        )
        require(all(not p.find() for p in ps), "complex")
        parts = [p.get_text(strip=True) for p in ps if p.get_text(strip=True)]
        text = "".join(parts)
        receipt.update(chars=len(text), paragraphs=len(parts))
        require(
            not re.search("下转|上接|转至|接上|转第|接第|未完待续|下续|续见|下接|另见第", text),
            "split",
        )
        require(
            text == doc.select_one("#ozoom").get_text(strip=True)
            and not body.select("table,img,iframe,script"),
            "mixed_content",
        )
        require(
            len(parts) >= 3 and len(text) >= 240 and text.endswith(("。", "？", "！")), "boundary"
        )
        receipt.update(
            status="bounded_for_review", text_sha256=hashlib.sha256(text.encode()).hexdigest()
        )
    except Hold as exc:
        receipt["reason"] = str(exc)
    except (requests.RequestException, OSError, UnicodeError):
        receipt["reason"] = "unavailable"
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paper", choices=PAPERS)
    parser.add_argument("--issue", type=date.fromisoformat)
    parser.add_argument("--edition", type=int)
    parser.add_argument("--title")
    parser.add_argument("--online", action="store_true")
    args = parser.parse_args()
    name, root, day, edition, title = PAPERS[args.paper]
    result = (
        probe(
            args.paper,
            args.issue or date.fromisoformat(day),
            args.edition if args.edition is not None else edition,
            args.title or title,
        )
        if args.online
        else {"paper": name, "root": root, "status": "offline"}
    )
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
