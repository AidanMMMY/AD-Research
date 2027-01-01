"""Chinese ISD open data. Do not assume an RSS description is the article."""

import hashlib
import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from lxml import etree

from app.services.news.acceptance import CONTINUATION, invalid_text
from app.services.news.crawler.types import RawArticle
from app.services.news.press_sampling import Hold, PublicReader, compact, document, require

SOURCE = "hk_isd_zh"
FEED = "https://www.info.gov.hk/gia/rss/general_zh.xml"
CREDIT = "香港特别行政区政府新闻处 · DATA.GOV.HK（知识产权归政府及有关机构所有）"
ZONE = ZoneInfo("Asia/Hong_Kong")


def candidates(data, now, stats):
    require(b"<!DOCTYPE" not in data.upper(), "xml")
    try:
        doc = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
    except etree.XMLSyntaxError as exc:
        raise Hold("xml") from exc
    require(doc.findtext("channel/title") == "香港特區政府新聞公報", "channel")
    seen = set()
    for item in doc.findall("channel/item")[:100]:
        try:
            url = item.findtext("link", "").strip()
            title = item.findtext("title", "").strip().lstrip("\u200b").strip()
            require(
                0 < len(title) <= 500 and item.findtext("guid") == url and url not in seen,
                "identity",
            )
            ts = parsedate_to_datetime(item.findtext("pubDate", ""))
            require(
                ts
                and ts.utcoffset() == timedelta(hours=8)
                and now - timedelta(hours=24) <= ts <= now,
                "time",
            )
            require(
                re.fullmatch(
                    r"https://www\.info\.gov\.hk/gia/general/"
                    + ts.strftime("%Y%m/%d/")
                    + r"P[0-9]{13}\.htm",
                    url,
                ),
                "path",
            )
            html = BeautifulSoup(item.findtext("description", ""), "html.parser")
            require(not html.select("table,img,script,iframe,style,[hidden]"), "mixed")
            for br in html.select("br"):
                br.replace_with("\n")
            for li in html.select("li"):
                li.insert_before("\n")
            text = "\n".join(
                s.strip() for s in html.get_text().replace("\u200b", "").splitlines() if s.strip()
            )
            require(
                600 <= len(text) < 7999
                and len(set(text.split())) >= 4
                and len(re.findall("[。！？]", text)) >= 4,
                "thin",
            )
            require(
                not invalid_text(text)
                and not re.search(
                    CONTINUATION + "|見附件|詳見附|另見附件|附件所列|附表|附圖|另附|下轉|上接第",
                    text,
                )
                and re.search(r"[。！？][」）]*$", text),
                "incomplete_filter",
            )
            seen.add(url)
            yield RawArticle(
                source=SOURCE,
                source_id=url.rsplit("/", 1)[1][:-4],
                url=url,
                title=title,
                body=text,
                author=CREDIT,
                published_at=ts,
                language="zh",
                market="macro",
            )
        except (TypeError, ValueError, OverflowError, Hold) as exc:
            stats[str(exc) if isinstance(exc, Hold) else "time"] += 1


def verify(article, raw):
    doc = document(raw)
    title = doc.select("#PRHeadlineSpan")
    parts = doc.select("#pressrelease")
    require(len(title) == 1 and compact(title[0].get_text()) == compact(article.title), "title")
    require(
        len(parts) == 1 and not parts[0].select("img,table,script,style,iframe,[hidden]"),
        "template",
    )

    stamp = article.published_at.astimezone(ZONE)
    expected = f"{stamp.year}年{stamp.month}月{stamp.day}日"
    labels = [compact(e.get_text()) for e in parts[0].select("div.mB15.f15")]
    require(len(labels) == 2 and labels.pop(0) == "完", "ending")
    require(
        len(labels) == 1
        and labels[0].startswith(expected)
        and labels[0].endswith(stamp.strftime("香港時間%H時%M分")),
        "page_time",
    )
    require(compact(parts[0].get_text()) == compact(article.body) + "完" + labels[0], "mismatch")
    article.extra = {
        "verified_rss": FEED,
        "original_sha256": hashlib.sha256(article.body.encode()).hexdigest(),
        "rights": "https://data.gov.hk/sc/terms-and-conditions",
    }
    return article


def collect(known, now=None, read=None, deferred=()):
    read = read or PublicReader(FEED)
    stats = Counter()
    rows = []
    held = []
    try:
        pool = list(candidates(read(FEED), now or datetime.now(UTC), stats))
        stats["candidates"] = len(pool)
        old = known([r.source_id for r in pool])
        for article in sorted(pool, key=lambda r: r.published_at, reverse=True):
            if article.source_id in old:
                stats["existing"] += 1
                continue
            if article.source_id in deferred:
                stats["deferred"] += 1
                continue
            if stats["checked"] >= 3:
                break
            stats["checked"] += 1
            raw = read(article.url)
            try:
                rows.append(verify(article, raw))
            except Hold as exc:
                held.append(article.source_id)
                stats[str(exc)] += 1
                if str(exc) == "access":
                    break
    except Hold as exc:
        stats[str(exc)] += 1
    return rows, {**stats, "held_ids": held}
