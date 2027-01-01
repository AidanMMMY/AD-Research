"""First-party NEA releases. Keep unsupported annexes and mixed pages out of research."""

import hashlib
import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from app.services.news.acceptance import CONTINUATION, invalid_text
from app.services.news.crawler.types import RawArticle
from app.services.news.press_sampling import Hold, compact, document, require

SOURCE = "cn_nea"
ROOT = "https://www.nea.gov.cn/"
PATH = re.compile(re.escape(ROOT) + r"(20\d{6})/([a-f0-9]{32})/c\.html")
SH = ZoneInfo("Asia/Shanghai")


class Release(RawArticle):
    """Only the page reader supplies verified releases to the normalizer."""


def _one(doc, selector):
    nodes = doc.select(selector)
    require(len(nodes) == 1, "template")
    return nodes[0]


def _meta(doc, key):
    return _one(doc, f'meta[name="{key}"]').get("content", "").strip()


def extract(raw, url, title, now):
    match = PATH.fullmatch(url)
    require(match, "identity")
    doc = document(raw)
    head = _one(doc, ".article-title")
    require(
        _meta(doc, "SiteDomain") == "www.nea.gov.cn"
        and _meta(doc, "ContentSource") == "国家能源局"
        and compact(_one(head, ".author").get_text()) == "来源：国家能源局",
        "origin",
    )
    name = _meta(doc, "ArticleTitle")
    require(
        8 <= len(name) <= 300
        and compact(name) == title
        and compact(head.get_text()).startswith(title),
        "title",
    )
    try:
        stamp = datetime.strptime(_meta(doc, "PubDate"), "%Y-%m-%d %H:%M:%S").replace(tzinfo=SH)
    except ValueError as exc:
        raise Hold("time") from exc
    day = stamp.date().isoformat()
    require(
        stamp.strftime("%Y%m%d") == match[1]
        and day == _meta(doc, "publishdate")
        and compact(_one(head, ".times").get_text()) == "发布时间：" + day
        and now - timedelta(days=7) <= stamp <= now,
        "time",
    )
    body = _one(doc, "#detail .article-content")
    require(
        not body.select(
            "p p,table,img,svg,video,audio,iframe,script,style,object,embed,form,button,[hidden],[aria-hidden=true]"
        ),
        "mixed",
    )
    for tag in [*body.parents, body, *body.find_all(True)]:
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
    require(
        not any(
            re.search(r"\.(?:pdf|docx?|xlsx?|zip|rar)($|[?#])", a["href"], re.I)
            for a in body.select("a[href]")
        ),
        "annex",
    )
    parts = [p.get_text().strip() for p in body.select("p") if p.get_text().strip()]
    text = "\n\n".join(parts)
    require(
        compact(text) == compact(body.get_text()) and len(parts) >= 2 and 240 <= len(text) < 10000,
        "structure",
    )
    require(
        not invalid_text(text)
        and not re.search(
            CONTINUATION + "|附件|附表|附图|下转|上接|未完待续|展开全文|不得转载|禁止转载|下一页",
            compact(text),
        )
        and not doc.select("a[rel=next]")
        and re.search(r"[。！？][”’）】]*$", text),
        "incomplete",
    )
    return Release(
        source=SOURCE,
        source_id=match[2],
        url=url,
        title=name,
        body=text,
        author="国家能源局",
        market="macro",
        language="zh",
        published_at=stamp.astimezone(UTC),
        extra={
            "original_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "paragraphs": len(parts),
        },
    )


def collect(read, known, now, deferred):
    stats = Counter()
    rows = []
    held = {}
    try:
        doc = document(read(ROOT))
        require(compact(doc.title.text) == "国家能源局", "masthead")
        pool = {}
        for a in doc.select("a[href]"):
            url = urljoin(ROOT, a["href"]).replace(
                "http://www.nea.gov.cn/", "https://www.nea.gov.cn/", 1
            )
            match = PATH.fullmatch(url)
            if not match:
                continue
            title = compact(a.get_text())
            if not title or not (now.astimezone(SH) - timedelta(days=7)).strftime(
                "%Y%m%d"
            ) <= match[1] <= now.astimezone(SH).strftime("%Y%m%d"):
                continue
            pool.setdefault(url, set()).add(title)
        require(doc.select('a[href*="/c.html"]'), "template")
        stats["candidates"] = len(pool)
        old = known([PATH.fullmatch(u)[2] for u in pool])
        # Check current editorial articles ahead of attachments and notices.
        for url, titles in sorted(
            pool.items(),
            key=lambda pair: (
                not any("负责同志" in t and "答记者问" in t for t in pair[1]),
                any(
                    re.search("关于印发|公告|关于公布|权责清单|关于修订|指导意见", t)
                    for t in pair[1]
                ),
            ),
        ):
            key = PATH.fullmatch(url)[2]
            if key in old:
                stats["existing"] += 1
                continue
            if key in deferred:
                stats["deferred"] += 1
                continue
            if stats["checked"] >= 4:
                break
            stats["checked"] += 1
            try:
                require(len(titles) == 1, "ambiguous")
                title = next(iter(titles))
                require(
                    not re.search("关于印发|公告|关于公布|权责清单|关于修订", title),
                    "document_review",
                )
                rows.append(extract(read(url), url, title, now))
            except Hold as exc:
                held[key] = str(exc)
                stats[str(exc)] += 1
                if str(exc) in {"access", "policy", "network", "cooldown", "http_error", "timeout"}:
                    break
    except Hold as exc:
        stats[str(exc)] += 1
    return rows, {**stats, "held": held}
