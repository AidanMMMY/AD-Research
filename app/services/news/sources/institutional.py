"""Small, separate first-party feed. Directory samples never become news by themselves."""

import hashlib
import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from app.services.news import press_queue, press_text
from app.services.news.crawler.types import RawArticle
from app.services.news.press_sampling import Hold, compact, document, require
from app.services.news.sources import uk_gov

SH = ZoneInfo("Asia/Shanghai")
SITES = {
    uk_gov.SOURCE: ("英国政府", uk_gov.PATH),
    "cn_cas_yx": (
        "中国科学院",
        re.compile(r"https://www\.cas\.cn/yx/(20\d{4})/t(20\d{6})_(\d+)\.shtml"),
    ),
    "cn_cas_office": (
        "中国科学院",
        re.compile(r"https://www\.cas\.cn/(?:yw|sygz)/(20\d{4})/t(20\d{6})_(\d+)\.shtml"),
    ),
    "cn_tj_gov": (
        "天津政务网",
        re.compile(
            r"https://www\.tj\.gov\.cn/sy/zwdt/(bmdt|gqdt)/(20\d{4})/t(20\d{6})_(\d+)\.html"
        ),
    ),
    "cn_zyshgzb": (
        "中央社会工作部",
        re.compile(
            r"https://www\.zyshgzb\.gov\.cn/n1/(20\d{2})/(\d{4})/c(459393|459387)-(\d+)\.html"
        ),
    ),
}

# Only offices observed signing their own releases in the corresponding column.
TIANJIN_COLUMNS = {
    "bmdt": ("47688", "部门动态", {"市应急管理局", "市农业农村委"}),
    "gqdt": ("47687", "各区动态", {"宁河区政府", "静海区政府", "东丽区政府"}),
}


def _tianjin(doc, match, day, title, now):
    column_id, column, offices = TIANJIN_COLUMNS[match[1]]
    require(
        match[2] == day.strftime("%Y%m")
        and match[3] == day.strftime("%Y%m%d")
        and press_text.meta(doc, "SiteName") == "天津政务网"
        and press_text.meta(doc, "SiteDomain") == "https://www.tj.gov.cn"
        and press_text.meta(doc, "SiteIDCode") == "1200000052"
        and press_text.meta(doc, "ColumnId") == column_id
        and press_text.meta(doc, "ColumnName") == column
        and press_text.meta(doc, "ArticleId") == match[4]
        and press_text.meta(doc, "ArticleIsFile") == "0"
        and not press_text.meta(doc, "ArticleFileTime"),
        "identity",
    )
    heading = press_text.one(doc, "div.qt-title_block > div.qt-title")
    press_text.visible_label(heading)
    require(
        compact(doc.title.text) == compact(title) + "_" + column + "_天津政务网"
        and compact(press_text.meta(doc, "ArticleTitle").replace("<br>", "")) == compact(title),
        "title",
    )
    source = press_text.meta(doc, "ContentSource")
    labels = doc.select("div.xw-xtitle > span.p-title")
    require(len(labels) == 2, "template")
    for label in labels:
        press_text.visible_label(label)
    require(source in offices and compact(labels[0].text) == "来源：" + source, "origin")
    stamp = press_text.meta(doc, "PubDate")
    # PubTime is a different CMS field. Do not substitute it for the visible release time.
    cms_stamp = press_text.meta(doc, "PubTime")
    try:
        cms_time = datetime.strptime(cms_stamp, "%Y-%m-%d %H:%M:%S").replace(tzinfo=SH)
    except ValueError as exc:
        raise Hold("date_conflict") from exc
    require(
        cms_time.date() == day
        and cms_time <= now
        and compact(labels[1].text) == "发布时间：" + compact(stamp[:16]),
        "date_conflict",
    )
    require(
        not re.search("未经授权|谢绝转载|禁止复制|不得转发|严禁转发", compact(doc.text)),
        "restriction",
    )
    zoom = press_text.one(doc, "div#zoom.xw-txt")
    editor = press_text.one(zoom, ":scope > div.TRS_UEDITOR")
    require(
        len(zoom.find_all(recursive=False)) == 1
        and not editor.find_all(lambda tag: tag.name not in {"p", "span", "strong", "b", "em"}),
        "mixed",
    )
    return source, stamp, {"column": column, "pub_date": stamp, "pub_time": cms_stamp}


class Release(RawArticle):
    """Bound to publication metadata and exact body, never a title-only item."""


def verified(raw):
    if not isinstance(raw, Release) or raw.source not in SITES or not raw.body:
        return False
    match = SITES[raw.source][1].fullmatch(raw.url)
    if raw.source == uk_gov.SOURCE and (
        raw.extra.get("parser") != "govuk_press_v1"
        or raw.extra.get("licence") != uk_gov.OGL
        or raw.language != "en"
        or raw.market != "macro"
    ):
        return False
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
    require(source != uk_gov.SOURCE, "identity")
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
    attributes = {}
    if source == "cn_tj_gov":
        author, stamp, attributes = _tianjin(doc, match, day, title, now)
        fmt = "%Y-%m-%d %H:%M:%S"
    elif source in {"cn_cas_yx", "cn_cas_office"}:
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
    if source == "cn_tj_gov":
        require(_tianjin(other, match, day, title2, now) == (author, stamp, attributes), "identity")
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
            **attributes,
        },
    )


def collect(source, read, known, now, deferred):
    if source == uk_gov.SOURCE:
        return uk_gov.collect(read, known, now, deferred)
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
        # A single numeric ID may only resolve to one of the permitted paths.
        # An ambiguous index must not make the sort order choose a publisher.
        repeated = {key for key, count in Counter(items.values()).items() if count > 1}
        old = known(list(items.values()))
        for day, url in sorted(items, reverse=True):
            key = items[day, url]
            if key in old or key in deferred:
                continue
            if source == "cn_tj_gov" and (key in repeated or len(links[day, url]) != 1):
                stats["held"][key] = "identity"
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
