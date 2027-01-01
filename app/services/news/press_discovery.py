"""Read-only checks for current editorial pages. No automatic text enrollment."""

import hashlib
import re
from datetime import datetime, timedelta
from functools import lru_cache
from urllib.parse import urljoin

from app.services.news import print_continuation as hz
from app.services.news.acceptance import CONTINUATION, invalid_text
from app.services.news.press_sampling import Hold, compact, document, require

ROOTS = {
    "人民网": "https://finance.people.com.cn/",
    "新华网": "https://www.news.cn/politics/",
    "杭州日报": hz.ROOT,
    "萧山日报": "https://xsrb.xsnet.cn/",
}
_ROUTES = {
    "人民网": r"n1/(20[0-9]{2}/[0-9]{4})/c[0-9]+-[0-9]+\.html",
    "新华网": r"(20[0-9]{6})/[a-f0-9]{32}/c\.html",
    "萧山日报": r"html/(20[0-9]{2}-[0-9]{2}/[0-9]{2})/content_[0-9]+_[0-9]+\.htm",
}


def _web(name, today, read, out):
    root = out["front"]
    index = document(read(root))
    require(name in index.title.get_text(), "masthead")
    choices = {}
    for a in index.select("a[href]"):
        url = urljoin(root, a["href"])
        match = re.fullmatch(re.escape(root) + _ROUTES[name], url)
        if not match:
            continue
        try:
            date = datetime.strptime(re.sub("[/-]", "", match[1]), "%Y%m%d").date()
        except ValueError:
            continue
        title = compact(a.get_text())
        if today - timedelta(days=6) <= date <= today and len(title) >= 5:
            choices.setdefault((date, url), set()).add(title)
    out["links"] = len(choices)
    require(choices, "no_stories")
    date, url = max(choices, key=lambda k: k[0])
    out.update(url=url, article_date=date.isoformat())
    titles = choices[date, url]
    doc = document(read(url))
    require(name in doc.title.get_text(), "masthead")
    headings = {compact(h.get_text()) for h in doc.select("h1")}
    matched = {t for t in titles if t in headings and t in compact(doc.title.get_text())}
    require(len(matched) == 1, "title")
    visible = compact(doc.get_text())
    require(
        date.isoformat() in visible or date.strftime("%Y年%m月%d日") in visible, "date_conflict"
    )
    selector = {"人民网": "#rm_txt_zw", "新华网": "#detailContent", "萧山日报": "founder-content"}[
        name
    ]
    nodes = doc.select(selector)
    require(len(nodes) == 1, "template")
    body = nodes[0]
    require(
        not body.select("p p,img,svg,audio,video,iframe,object,table,script,style,form"), "mixed"
    )
    for tag in [*body.parents, body, *body.find_all()]:
        require(
            not tag.has_attr("hidden")
            and tag.get("aria-hidden") != "true"
            and not re.search(
                r"display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:;|$)|line-clamp",
                tag.get("style", ""),
                re.I,
            ),
            "visibility",
        )
    lines = [p.get_text(strip=True) for p in body.select("p") if p.get_text(strip=True)]
    text = "\n".join(lines)
    require(compact(text) == compact(body.get_text()), "unmatched_text")
    require(len(lines) >= 2 and len(text) >= 240, "thin")
    require(
        not invalid_text(text) and not re.search(CONTINUATION + "|未完待续|下续|展开全文", text),
        "continuation",
    )
    require(re.search("[。！？][”’）】]*$", text), "ending")
    out.update(
        state="bounded",
        chars=len(text),
        paragraphs=len(lines),
        digest=hashlib.sha256(compact(text).encode()).hexdigest(),
    )


def _local(today, read, out):
    prefix = f"{hz.ROOT}{today:%Y/%m/%d}/"
    key = f"{today:%Y%m%d}"
    out["front"] = prefix + f"page_list_{key}.html"
    index = document(read(out["front"]))
    view = f"page_detail_1_{key}A01.html"
    require(any(a["href"] == view for a in index.select(".pages-list li > a[href]")), "issue")
    listing = f"article_list_1_{key}A01.html"
    page = document(read(prefix + view))
    require(any(t["src"] == listing for t in page.select("iframe[src]")), "template")
    menu = document(read(prefix + listing))
    names = [
        a.get_text(strip=True)
        for a in menu.select(".page-list > li > a[href]")
        if a.get_text(strip=True)
    ]
    out["links"] = len(names)
    require(names, "no_stories")
    joined = hz.join_issue(
        today, names[today.toordinal() % len(names)], 1, read, allow_standalone=True
    )
    text = "".join(p.text for p in joined.paragraphs)
    require(not invalid_text(text), "access")
    out.update(
        url=joined.sections[0]["article"],
        state="bounded",
        parts=len(joined.sections),
        chars=len(text),
        paragraphs=len(joined.paragraphs),
        digest=hashlib.sha256(compact(text).encode()).hexdigest(),
    )


def check(name, today, read):
    out = {"issue": today.isoformat(), "front": ROOTS[name]}

    @lru_cache(maxsize=7)
    def bounded(url):
        require(bounded.cache_info().misses <= 7, "limit")
        return read(url)

    try:
        if name == "杭州日报":
            _local(today, bounded, out)
        else:
            _web(name, today, bounded, out)
    except Hold as exc:
        out["state"] = str(exc)
    except hz.Hold as exc:
        out["state"] = (
            "continuation"
            if str(exc) in {"unsupported_layout", "truncated", "missing_page", "limit"}
            else "template"
        )
    return out
