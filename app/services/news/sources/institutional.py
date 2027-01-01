"""Small, separate first-party feed. Directory samples never become news by themselves."""

import hashlib
import re
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from app.services.news import press_queue, press_text
from app.services.news.crawler.types import RawArticle
from app.services.news.press_sampling import Hold, compact, document, require

SH = ZoneInfo("Asia/Shanghai")
SITES = {
    "cn_cas_yx": (
        "中国科学院",
        re.compile(r"https://www\.cas\.cn/yx/(20\d{4})/t(20\d{6})_(\d+)\.shtml"),
    ),
    "cn_cas_office": (
        "中国科学院",
        re.compile(r"https://www\.cas\.cn/(?:yw|sygz)/(20\d{4})/t(20\d{6})_(\d+)\.shtml"),
    ),
    "cn_zyshgzb": (
        "中央社会工作部",
        re.compile(
            r"https://www\.zyshgzb\.gov\.cn/n1/(20\d{2})/(\d{4})/c(459393|459387)-(\d+)\.html"
        ),
    ),
}


class Release(RawArticle):
    """Bound to publication metadata and exact body, never a title-only item."""


def verified(raw):
    if not isinstance(raw, Release) or raw.source not in SITES or not raw.body:
        return False
    match = SITES[raw.source][1].fullmatch(raw.url)
    return bool(
        match
        and raw.source_id == match.groups()[-1]
        and raw.extra.get("original_sha256") == hashlib.sha256(raw.body.encode()).hexdigest()
        and raw.extra.get("page") == raw.url
        and raw.extra.get("issued") == raw.published_at.isoformat()
        and raw.extra.get("headline") == raw.title
        and raw.extra.get("origin") == raw.author
    )


def parse(source, url, day, titles, raw, now):
    name, pattern = SITES[source]
    match = pattern.fullmatch(url)
    require(match, "identity")
    doc = document(raw)
    require(
        not re.search(
            r"不得转载|禁止转载|禁止抓取|不得复制|严禁转载|不得摘编|下一页|下页|全文下载",
            compact(doc.text),
        ),
        "restriction",
    )
    receipt = {"url": url, "article_date": day.isoformat()}
    title, body = press_text.extract(doc, day, titles, receipt)
    require(
        len(title) <= 300
        and len(body) < 10000
        and not re.search("附件|附表|附图|下载全文|详见链接|请点击|下转|上接", body),
        "annex",
    )
    if source in {"cn_cas_yx", "cn_cas_office"}:
        require(match[1] == day.strftime("%Y%m") and match[2] == day.strftime("%Y%m%d"), "identity")
        origin = press_text.meta(doc, "ContentSource")
        author = origin.removesuffix(",中国科学院")
        if source == "cn_cas_office":
            column = "院内要闻" if "/yw/" in url else "工作进展"
            require(
                press_text.meta(doc, "SiteDomain") == "www.cas.cn"
                and press_text.meta(doc, "SiteName") == name
                and press_text.meta(doc, "ColumnName") == column
                and compact(press_text.meta(doc, "ArticleTitle")) == compact(title),
                "identity",
            )
            require(origin == "办公厅,中国科学院", "origin")
        else:
            require(
                re.fullmatch(r"[\u4e00-\u9fff]{2,30}(?:研究所|研究院|信息中心)", author), "origin"
            )
        stamp = press_text.meta(doc, "PubDate")
        labels = [
            s
            for s in doc.select("div.fl_all")
            if compact(s.text)
            == stamp[:10].replace("-", "年", 1).replace("-", "月") + "日" + author
        ]
        require(len(labels) == 1, "origin")
        press_text.visible_label(labels[0])
        if source == "cn_cas_office":
            author = "中国科学院办公厅"
        fmt = "%Y-%m-%d %H:%M"
    else:
        require(
            match[1] + match[2] == day.strftime("%Y%m%d")
            and press_text.meta(doc, "contentid") == match[4]
            and press_text.meta(doc, "catalogs") == match[3],
            "identity",
        )
        author = name
        origin_label = press_text.one(doc, "span.origin")
        press_text.visible_label(origin_label)
        require(
            press_text.meta(doc, "source") == "来源：" + author
            and compact(origin_label.text) == "|来源：" + author,
            "origin",
        )
        stamp = compact(press_text.one(doc, "span.date").text)
        fmt = "%Y年%m月%d日%H:%M"
    try:
        issued = datetime.strptime(stamp, fmt).replace(tzinfo=SH)
    except ValueError as exc:
        raise Hold("date_conflict") from exc
    require(
        issued.date().isoformat() == receipt["article_date"]
        and now - timedelta(days=7) <= issued <= now,
        "date_conflict",
    )
    # A second HTML parser must recover all of the same paragraphs in order.
    from bs4 import BeautifulSoup

    other = BeautifulSoup(raw.decode("utf-8-sig", errors="replace"), "lxml")
    second = {"url": url}
    title2, body2 = press_text.extract(other, day, titles, second)
    require(title == title2 and body == body2, "unmatched_text")
    published = issued.astimezone(UTC)
    return Release(
        source=source,
        source_id=match.groups()[-1],
        url=url,
        title=title,
        body=body,
        author=author,
        published_at=published,
        language="zh",
        market="cn_a",
        extra={
            "original_sha256": hashlib.sha256(body.encode()).hexdigest(),
            "html_sha256": hashlib.sha256(raw).hexdigest(),
            "page": url,
            "issued": published.isoformat(),
            "headline": title,
            "origin": author,
            "path_date": day.isoformat(),
            "paragraphs": receipt["paragraphs"],
            "parser": "institutional_v1",
        },
    )


def collect(source, read, known, now, deferred):
    name, pattern = SITES[source]
    front = press_queue.targets()[name][0]
    stats = {"checked": 0, "held": {}}
    rows = []
    try:
        index = document(read(front))
        require(name in compact(index.title.text), "masthead")
        links = press_queue._links(index, front, now.astimezone(SH).date())
        items = {k: m.groups()[-1] for k in links if (m := pattern.fullmatch(k[1]))}
        stats["candidates"] = len(items)
        require(items, "no_stories")
        old = known(list(items.values()))
        for day, url in sorted(items, reverse=True):
            key = items[day, url]
            if key in old or key in deferred:
                continue
            if stats["checked"] >= 4:
                break
            stats["checked"] += 1
            try:
                raw = read(url)
            except Hold as exc:
                stats["held"][key] = str(exc)
                raise
            try:
                item = parse(source, url, day, links[day, url], raw, now)
                rows.append(item)
                old.add(key)
            except Hold as exc:
                stats["held"][key] = str(exc)
                if str(exc) in {"access", "policy", "restriction"}:
                    raise
    except Hold as exc:
        stats["stop"] = str(exc)
    return rows, stats
