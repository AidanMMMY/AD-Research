"""Structural sampling. A complete-looking sample alone never authorizes ingestion."""

import hashlib
import re
from datetime import datetime
from urllib.parse import urlsplit

from app.services.news.acceptance import CONTINUATION, invalid_text
from app.services.news.press_sampling import Hold, compact, require

# Selectors apply only to the reviewed host. In particular, CAS also has three
# unrelated .ykjj_txt summaries on the same page.
LAYOUTS = {
    "www.cas.cn": ("h2.xl_title", "div.xl_content"),
    "www.tj.gov.cn": ("div.qt-title_block > div.qt-title", "div#zoom.xw-txt"),
    "www.spb.gov.cn": ("h2", "div.detail-news"),
    "www.zyshgzb.gov.cn": ("h1.title", ".content-article .article-context"),
    "cn.chinadaily.com.cn": ("h1", "div.Artical_Content > div#Content"),
    "www.workercn.cn": ("h1.ctitle", "div.left div.ccontent"),
    "www.iygw.cn": ("h3", "div.main div.content1"),
    "www.gjnews.cn": ("h3", "#left div.list_left_nr"),
    "www.bbnews.cn": ("div.title.wrapper", "#track-text.content.wrapper"),
    "www.rmlt.com.cn": ("h1.article-title", "div.inner .article-content"),
    "www.idcpc.org.cn": ("h3.xl_h3", "div.content_wx_pic .TRS_Editor"),
}
POSTAL_PATH = re.compile(r"/gjyzj/c100015/c100016/(20\d{2})(\d{2})/[a-f0-9]{32}\.shtml")
DEFAULT = (
    "h1",
    "founder-content, #ozoom, .TRS_Editor, #contentText, #articleContent, .article-content, .article_content, .articleText, .article-body, #ContentBody, #zoom, #detailContent, article",
)


def one(doc, selector):
    matches = doc.select(selector)
    require(len(matches) == 1, "template")
    return matches[0]


def meta(doc, name):
    return one(doc, f'meta[name="{name}"]').get("content", "").strip()


def visible(tag):
    require(
        not tag.has_attr("hidden")
        and str(tag.get("aria-hidden", "")).lower() != "true"
        and not re.search(
            r"display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0|line-clamp",
            tag.get("style", ""),
            re.I,
        ),
        "visibility",
    )


def visible_label(tag):
    for node in [*tag.parents, tag, *tag.find_all()]:
        visible(node)


def publication_day(doc, host, day):
    if host == "www.cas.cn":
        try:
            issued = datetime.strptime(meta(doc, "PubDate"), "%Y-%m-%d %H:%M").date()
        except ValueError as exc:
            raise Hold("date_conflict") from exc
        # A path can reflect a different CMS day. Two publication fields must agree.
        dates = {
            compact(s.text)
            for s in doc.select("div.fl_all span")
            if re.fullmatch(r"20\d\d年\d\d月\d\d日", compact(s.text))
        }
        require(
            abs((issued - day).days) <= 1 and dates == {issued.strftime("%Y年%m月%d日")},
            "date_conflict",
        )
        return issued
    selectors = {
        "www.workercn.cn": "span.time",
        "www.zyshgzb.gov.cn": "span.date",
        "www.iygw.cn": "span.publishDate",
        "cn.chinadaily.com.cn": "span.Artical_Share_Date",
        "www.rmlt.com.cn": "span.date",
    }
    if host in selectors:
        stamp = one(doc, selectors[host])
        visible(stamp)
        label = compact(stamp.text)
        require(
            any(label.startswith(d) for d in [day.isoformat(), day.strftime("%Y年%m月%d日")]),
            "date_conflict",
        )
        if host in {"www.workercn.cn", "www.zyshgzb.gov.cn", "cn.chinadaily.com.cn"}:
            require(meta(doc, "publishdate").split(" ")[0] == day.isoformat(), "date_conflict")
    else:
        text = compact(doc.get_text())
        require(
            any(
                x in text
                for x in (day.isoformat(), day.strftime("%Y年%m月%d日"), day.strftime("%Y/%m/%d"))
            ),
            "date_conflict",
        )
    return day


def furniture(host, body):
    # Remove known editorial signatures only at the end. Never drop an arbitrary table.
    if host == "www.zyshgzb.gov.cn":
        for table in body.select(":scope > center > table"):
            if (
                table.attrs == {"align": "center", "border": "0", "width": "40%"}
                and not compact(table.text)
                and [x.name for x in table.find_all(True)] == ["tr"]
            ):
                table.decompose()
        footer = body.select(":scope > p.editor.g-text-right")
        pattern = r"\(责编：[\u4e00-\u9fff]{2,8}签发：[\u4e00-\u9fff]{2,8}\)"
    elif host == "cn.chinadaily.com.cn":
        footer = body.select(":scope > div.Artical_ZB")
        pattern = r"【责任编辑：[\u4e00-\u9fff]{2,8}】"
    else:
        return
    if footer:
        require(
            len(footer) == 1
            and footer[0].find_next_sibling() is None
            and not footer[0].find_all(lambda tag: tag.name not in {"span", "b"})
            and re.fullmatch(pattern, compact(footer[0].text)),
            "template",
        )
        footer[0].decompose()


def _regional_titles(doc, url, titles):
    """Directory sampling only. Never treat a local byline as a ministry release."""
    match = re.fullmatch(r"https://www\.zyshgzb\.gov\.cn/n1/20\d{2}/\d{4}/c459403-(\d+)\.html", url)
    if not match or len(titles) != 1:
        return titles
    region, separator, subject = next(iter(titles)).partition("|")
    local = {"重庆": "重庆社会工作瞭望", "福建": "福建社会工作"}.get(region)
    if not local or not separator or not subject or "|" in subject:
        return titles
    origin = one(doc, "span.origin")
    visible_label(origin)
    require(
        meta(doc, "catalogs") == "459403"
        and meta(doc, "contentid") == match[1]
        and meta(doc, "source") == "来源：" + local
        and compact(origin.text) == "|来源：" + local,
        "origin",
    )
    # Retain every character except the specific navigation delimiter.
    require(compact(doc.title.text) == region + subject + "--中共中央社会工作部", "title")
    return {region + subject}


def _postal_identity(doc, day, titles, url):
    """Sampling only. A bureau portal may host another publisher's work."""
    match = POSTAL_PATH.fullmatch(urlsplit(url).path)
    require(
        match
        and match[1] + match[2] == day.strftime("%Y%m")
        and meta(doc, "SiteIDCode") == "bm71000001"
        and meta(doc, "SiteName") == "中华人民共和国国家邮政局"
        and meta(doc, "SiteDomain") == "https://www.spb.gov.cn"
        and meta(doc, "ColumnName") == "行业要闻",
        "identity",
    )
    headline = one(doc, "h2")
    label = one(doc, "div.info p.laiyuan")
    for node in (headline, label):
        visible_label(node)
    require(titles == {compact(headline.text)} == {compact(meta(doc, "ArticleTitle"))}, "title")
    origin = compact(meta(doc, "ContentSource"))
    require(
        origin not in {"", "未知", "暂无", "不详", "无", "—"}
        and compact(label.text) == "来源：" + origin,
        "origin",
    )
    dates = [p for p in doc.select("div.info p") if compact(p.text).startswith("日期：")]
    try:
        issued = datetime.strptime(meta(doc, "PubDate"), "%Y-%m-%d %H:%M:%S")
    except ValueError as exc:
        raise Hold("date_conflict") from exc
    require(
        len(dates) == 1
        and compact(dates[0].text) == "日期：" + day.isoformat()
        and issued.date() == day,
        "date_conflict",
    )
    visible_label(dates[0])


def extract(doc, day, titles, result):
    host = urlsplit(result.get("url", "")).hostname
    head, selector = LAYOUTS.get(host, DEFAULT)
    if doc.select("div.page_content video, #con video"):
        raise Hold("video")
    if host == "www.zyshgzb.gov.cn":
        titles = _regional_titles(doc, result["url"], titles)
    if host == "www.spb.gov.cn":
        _postal_identity(doc, day, titles, result["url"])
    heads = {compact(h.text): h for h in doc.select(head) if compact(h.text) in titles}
    require(len(heads) == 1 and next(iter(heads)) in compact(doc.title.text), "title")
    heading = next(iter(heads.values()))
    for tag in [heading, *heading.parents]:
        visible(tag)
    issued = publication_day(doc, host, day)
    if issued != day:
        result.update(path_date=day.isoformat(), article_date=issued.isoformat())
    nodes = doc.select(selector)
    require(nodes and all(node in nodes[-1].parents for node in nodes[:-1]), "template")
    body = nodes[-1]
    for tag in [*body.parents, body, *body.find_all()]:
        visible(tag)
    if body.select("video,audio"):
        raise Hold("video")
    furniture(host, body)
    require(
        not body.select(
            "img,picture,canvas,svg,iframe,object,embed,table,script,noscript,style,form,button,p p"
        ),
        "mixed",
    )
    require(
        not doc.select("a[rel~=next]")
        and not any(
            re.search(r"\.(pdf|docx?|xlsx?|zip|rar)(?:$|[?#])", a["href"], re.I)
            for a in body.select("a[href]")
        ),
        "continuation",
    )
    lines = [p.get_text().strip() for p in body.select("p") if p.get_text().strip()]
    text = "\n".join(lines)
    require(compact(text) == compact(body.get_text()), "unmatched_text")
    require(len(lines) >= 2 and 240 <= len(text) < 30000, "thin")
    require(
        not invalid_text(text)
        and not re.search(
            CONTINUATION
            + "|转第|未完待续|下续|展开全文|阅读全文|下一页|登录后|解锁全文|继续阅读|展开剩余|付费解锁",
            compact(doc.get_text()),
        ),
        "continuation",
    )
    require(re.search("[。！？][”’）】]*$", text), "ending")
    result.update(
        state="text_candidate",
        chars=len(text),
        paragraphs=len(lines),
        digest=hashlib.sha256(compact(text).encode()).hexdigest(),
    )
    return heading.get_text().strip(), text
