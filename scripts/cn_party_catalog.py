"""Versioned offline provincial party-paper discovery. Never crawl target URLs.

The two directories serve different purposes: classification vs navigation.
A changed link is review material only. No candidate enables ingestion.
"""

import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

CLASSIFICATION = "https://cpc.people.com.cn/GB/347922/350112/index.html"
NAVIGATION = "https://cpc.people.com.cn/n1/2021/0115/c64162-32000419.html"
CHECKED = "2027-01-01T21:27:02+08:00"
NAVIGATION_SHA256 = "e718c812040475092fb8780ad704634783a5ad343fe887d0f4b89ef1aed5c00b"
# The fourth column is the later navigation target. The last is the older directory host.
# Manual link type hints. Do not synthesize missing sites from hostnames.
_DIRECTORY = (
    (
        "北京",
        "北京日报",
        "edition",
        "https://bjrbdzb.bjd.com.cn/bjrb/paperindex.htm",
        "bjrb.bjd.com.cn",
    ),
    ("天津", "天津日报", "edition", "http://epaper.tianjinwe.com/tjrb", "epaper.tianjinwe.com"),
    ("河北", "河北日报", "edition", "http://epaper.hebnews.cn/", "epaper.hebnews.cn"),
    ("山西", "山西日报", "edition", "http://epaper.sxrb.com/index.shtml", "epaper.daynews.com.cn"),
    ("内蒙古", "内蒙古日报", "edition", "http://szb.northnews.cn/nmgrb/", "szb.northnews.cn"),
    (
        "辽宁",
        "辽宁日报",
        "edition",
        "https://epaper.lnd.com.cn/lnrbindex.html",
        "epaper.lnd.com.cn",
    ),
    (
        "吉林",
        "吉林日报",
        "edition",
        "http://jlrbszb.dajilin.com/pc/paper/layout/",
        "jlrbszb.chinajilin.com.cn",
    ),
    (
        "黑龙江",
        "黑龙江日报",
        "edition",
        "http://epaper.hljnews.cn/hljrb/pc/layout/index.html",
        "epaper.hljnews.cn",
    ),
    (
        "上海",
        "解放日报",
        "edition",
        "https://www.jfdaily.com/journal/getHomePage.htm",
        "newspaper.jfdaily.com",
    ),
    ("江苏", "新华日报", "unknown", "http://xh.xhby.net/", "www.xhby.net"),
    ("浙江", "浙江日报", "site", "http://www.zjdaily.com.cn/", "zjdaily.zjol.com.cn"),
    (
        "安徽",
        "安徽日报",
        "edition",
        "https://szb.ahnews.com.cn/ahrb/layout",
        "epaper.anhuinews.com",
    ),
    ("福建", "福建日报", "unknown", "https://fjrb.fjdaily.com/pc/col", "fjrb.fjsen.com"),
    ("江西", "江西日报", "edition", "http://epaper.jxxw.com.cn", "epaper.jxnews.com.cn"),
    ("山东", "大众日报", "edition", "http://paper.dzwww.com/dzrb/", "paper.dzwww.com"),
    ("河南", "河南日报", "edition", "http://newpaper.dahe.cn/hnrb/", "newpaper.dahe.cn"),
    (
        "湖北",
        "湖北日报",
        "edition",
        "https://epaper.hubeidaily.net/pc/column/index.html",
        "hbrb.cnhubei.com",
    ),
    (
        "湖南",
        "湖南日报",
        "edition",
        "http://epaper.voc.com.cn/hnrb/paperindex.htm",
        "hnrb.voc.com.cn",
    ),
    ("广东", "南方日报", "edition", "http://epaper.southcn.com/nfdaily/", "www.nfdaily.cn"),
    ("广西", "广西日报", "unknown", "http://gxrb.gxnews.com.cn/", "gxrb.gxnews.com.cn"),
    ("海南", "海南日报", "unknown", "https://news.hndaily.cn/", "www.hndaily.com.cn"),
    ("重庆", "重庆日报", "edition", "https://epaper.cqrb.cn/html/cqrb/", "cqrbepaper.cqnews.net"),
    ("四川", "四川日报", "edition", "http://epaper.scdaily.cn/", "epaper.scdaily.cn"),
    ("贵州", "贵州日报", "edition", "https://szb.eyesnews.cn", "gzrb.gog.com.cn"),
    ("云南", "云南日报", "unknown", "http://yndaily.yunnan.cn/", "www.yndaily.com"),
    (
        "西藏",
        "西藏日报",
        "edition",
        "http://epaper.chinatibetnews.com/xzrb",
        "epaper.chinatibetnews.com",
    ),
    ("陕西", "陕西日报", "edition", "http://esb.sxdaily.com.cn/pc/layout/", "www.sxdaily.com.cn"),
    (
        "甘肃",
        "甘肃日报",
        "edition",
        "https://szb.gansudaily.com.cn/gsrb/",
        "gsrb.gansudaily.com.cn",
    ),
    ("青海", "青海日报", "edition", "https://epaper.tibet3.com", "epaper.tibet3.com"),
    ("宁夏", "宁夏日报", "edition", "https://szb.nxrb.cn", "szb.nxnet.cn"),
    ("新疆", "新疆日报", "unknown", "http://xjrb.ts.cn/", "www.xjdaily.com.cn"),
)


def catalog() -> list[dict]:
    """Return a fresh, offline inventory, with dated checks separate from directory hints."""
    rows = []
    for province, paper, kind, link, previous in _DIRECTORY:
        item = {
            "province": province,
            "paper": paper,
            "level": "省级党委机关报",
            "classification_url": CLASSIFICATION,
            "source_url": NAVIGATION,
            "checked_at": CHECKED,
            "directory_url": link,
            "older_directory_host": previous,
            "directory_hosts_differ": previous != urlsplit(link).hostname,
            "kind_hint": kind,
            "site_url": link if kind == "site" else None,
            "edition_url": link if kind == "edition" else None,
            "channel_url": None,
            "entry_checked_at": None,
            "status": "directory_only",
            "article_url": None,
            "rights_verified": False,
            "auto_admit": False,
        }
        if province == "北京":
            item.update(status="robots_disallowed", entry_checked_at="2027-01-01T21:27+08:00")
        elif province == "浙江":
            item.update(
                status="one_bounded_sample",
                edition_url="https://zjrb.zjol.com.cn/",
                article_url="https://zjrb.zjol.com.cn/html/2027-01/01/content_3958968.htm?div=-1",
                entry_checked_at="2027-01-01T21:12+08:00",
            )
        elif province == "重庆":
            item.update(
                status="redirect_shell",
                edition_url="https://epaper.cqrb.cn/cqrb/",
                entry_checked_at="2027-01-01T21:27:10+08:00",
            )
        rows.append(item)
    return rows


def _http(link: str) -> bool:
    try:
        url = urlsplit(link)
        return (
            url.scheme in ("http", "https")
            and bool(url.hostname)
            and url.username is None
            and url.port in (None, 80, 443)
            and not re.search(r"[\s\\\x00-\x1f]", link)
        )
    except ValueError:
        return False


def discover(html: bytes) -> list[dict]:
    """Diff local navigation HTML by exact masthead, retaining all 31 denominators."""
    if len(html) > 1_000_000:
        raise ValueError("unexpected directory size")
    doc = BeautifulSoup(html, "html.parser")
    if not doc.title or "报刊导航" not in doc.title.get_text():
        raise ValueError("not the paper navigation page")
    seen = {}
    for a in doc.select("a[href]"):
        label = "".join(a.get_text().split())
        seen.setdefault(label, set()).add(a["href"].strip())
    results = []
    for row in catalog():
        links = seen.get(row["paper"], set())
        candidate = next(iter(links)) if len(links) == 1 else None
        if not links:
            state = "missing"
        elif not candidate or not _http(candidate):
            state, candidate = "review", None
        elif candidate != row["directory_url"]:
            state = "changed"
        else:
            state = "unchanged"
        results.append(dict(row, comparison=state, candidate_url=candidate))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare", type=Path, help="Local copy of the navigation page")
    args = parser.parse_args()
    if args.compare:
        with args.compare.open("rb") as f:
            rows = discover(f.read(1_000_001))
    else:
        rows = catalog()
    print(json.dumps(rows, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
