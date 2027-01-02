"""GOV.UK Atom is discovery only. Compare published press releases to structured text."""

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from lxml import etree
from sqlalchemy import or_, select

from app.services.news._model_loader import NewsArticle
from app.services.news.acceptance import invalid_text
from app.services.news.press_sampling import Hold, compact, document, require
from app.services.news.press_text import meta, one, visible_label

SOURCE = "uk_gov_news"
ROOT = "https://www.gov.uk"
FEED = ROOT + "/search/news-and-communications.atom"
PATH = re.compile(re.escape(ROOT) + r"/government/news/([a-z0-9][a-z0-9-]{1,180})")
OGL = "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/"
ATOM = "{http://www.w3.org/2005/Atom}"
LONDON = ZoneInfo("Europe/London")


def _stamp(value):
    try:
        dt = datetime.fromisoformat(value)
        require(dt.tzinfo is not None, "date_conflict")
        return dt.astimezone(UTC)
    except (TypeError, ValueError, OverflowError) as exc:
        raise Hold("date_conflict") from exc


def entries(raw, now, stats):
    require(b"<!DOCTYPE" not in raw.upper(), "xml")
    try:
        feed = etree.fromstring(raw, etree.XMLParser(resolve_entities=False, no_network=True))
    except etree.XMLSyntaxError as exc:
        raise Hold("xml") from exc
    require(
        feed.tag == ATOM + "feed"
        and feed.findtext(ATOM + "id") == "tag:www.gov.uk,2005:/search/news-and-communications"
        and feed.findtext(ATOM + "title") == "News and communications"
        and feed.findtext(ATOM + "author/" + ATOM + "name") == "HM Government"
        and [x.get("href") for x in feed.findall(ATOM + "link") if x.get("rel") == "self"]
        == [FEED],
        "masthead",
    )
    items = {}
    for item in feed.findall(ATOM + "entry")[:40]:
        links = item.findall(ATOM + "link")
        if len(links) != 1 or links[0].get("rel") != "alternate":
            continue
        url = links[0].get("href", "")
        match = PATH.fullmatch(url)
        if not match:
            continue
        key = match[1]
        try:
            require(
                item.findtext(ATOM + "id") == "tag:www.gov.uk,2005:" + url.removeprefix(ROOT)
                and all(len(item.findall(ATOM + k)) == 1 for k in ("title", "updated", "id"))
                and key not in items,
                "identity",
            )
            title = item.findtext(ATOM + "title", "").strip()
            require(6 <= len(title) <= 500, "title")
            updated = _stamp(item.findtext(ATOM + "updated"))
            require(now - timedelta(days=7) <= updated <= now, "date_conflict")
            items[key] = (updated, url, title)
        except Hold as exc:
            stats["held"][key] = str(exc)
    return items


def _unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "template")
    return result


def _structured(doc):
    articles = []
    for script in doc.select('script[type="application/ld+json"]'):
        try:
            node = json.loads(script.string or "", object_pairs_hook=_unique)
        except (ValueError, RecursionError) as exc:
            raise Hold("template") from exc
        if isinstance(node, dict) and node.get("@type") == "NewsArticle":
            articles.append(node)
    require(len(articles) == 1, "template")
    article = articles[0]
    require(
        all(isinstance(article.get(k), dict) for k in ("author", "publisher", "mainEntityOfPage"))
        and isinstance(article.get("articleBody"), str),
        "template",
    )
    return article


def _paragraphs(body):
    visible_label(body)
    # Reject whole documents with a table, embed, file attachment or unaccounted text.
    require(
        not body.find_all(
            lambda n: n.name
            not in {"p", "ul", "li", "h2", "h3", "blockquote", "a", "abbr", "em", "strong"}
        )
        and not body.select("p p, li li, li p")
        and not any(
            re.search(r"\.(?:pdf|docx?|xlsx?|zip)(?:$|[?#])|^mailto:", a["href"], re.I)
            for a in body.select("a[href]")
        ),
        "mixed",
    )
    parts = [n.text.strip() for n in body.select("p,li,h2,h3") if n.text.strip()]
    require(
        len(body.select("p")) >= 2 and compact("".join(parts)) == compact(body.text),
        "unmatched_text",
    )
    return parts


def parse(raw, url, title, updated, now):
    from app.services.news.sources.institutional import Release

    match = PATH.fullmatch(url)
    require(match, "identity")
    doc = document(raw)
    kind = one(doc, "main .gem-c-heading__context")
    visible_label(kind)
    require(
        meta(doc, "govuk:format") == "press_release"
        and meta(doc, "govuk:publishing-app") == "whitehall"
        and meta(doc, "govuk:schema-name") == "news_article"
        and kind.text.strip() == "Press release"
        and one(doc, "link[rel=canonical]").get("href") == url,
        "identity",
    )
    article = _structured(doc)
    require(
        article["mainEntityOfPage"].get("@id") == url
        and article["publisher"].get("url") == ROOT
        and article["publisher"].get("name") == "GOV.UK",
        "identity",
    )
    author = meta(doc, "govuk:primary-publishing-organisation")
    author_url = article["author"].get("url")
    require(
        article["author"].get("@type") == "Organization"
        and article["author"].get("name") == author
        and 3 <= len(author) <= 200
        and isinstance(author_url, str)
        and re.fullmatch(r"/government/organisations/[a-z0-9-]+", author_url.removeprefix(ROOT))
        and author_url.startswith(ROOT + "/"),
        "origin",
    )
    data = one(doc, "main .gem-c-metadata")
    visible_label(data)
    dates = data.select("dd")
    require(
        len(dates) == 2 and [x.text.strip() for x in data.select("dt")] == ["From:", "Published:"],
        "template",
    )
    require(
        any(
            a["href"] == author_url.removeprefix(ROOT) and a.text.strip() == author
            for a in dates[0].select("a[href]")
        ),
        "origin",
    )
    published = _stamp(meta(doc, "govuk:first-published-at"))
    london = published.astimezone(LONDON)
    require(
        now - timedelta(days=7) <= published <= now
        and published
        == updated
        == _stamp(meta(doc, "govuk:public-updated-at"))
        == _stamp(article.get("datePublished"))
        == _stamp(article.get("dateModified"))
        and dates[1].text.strip() == f"{london.day} {london.strftime('%B %Y')}",
        "date_conflict",
    )
    header = one(doc, "main h1")
    lead = one(doc, "main p.gem-c-lead-paragraph")
    for tag in (header, lead):
        visible_label(tag)
    require(header.text.strip() == article.get("name") == title, "title")
    require(
        one(doc, f'a[href="{OGL}"]').text.strip() == "Open Government Licence v3.0"
        and not re.search(
            r"©|copyright|all rights reserved|third.party rights|licence does not apply|under licence from",
            one(doc, "main").text,
            re.I,
        ),
        "restriction",
    )
    intro = lead.text.strip()
    require(intro and article.get("description") == intro, "unmatched_text")
    section = one(doc, "main div.gem-c-govspeak")
    body = one(section, ":scope > div.govspeak")
    require(
        len(section.find_all(recursive=False)) == 1 and compact(section.text) == compact(body.text),
        "mixed",
    )
    parts = _paragraphs(body)
    replica = BeautifulSoup(article["articleBody"], "lxml")
    copy = one(replica, "div.govspeak")
    require(
        compact(replica.text) == compact(copy.text) and _paragraphs(copy) == parts, "unmatched_text"
    )
    text = "\n\n".join([intro, *parts])
    # Long pages are intact but not yet eligible for research. Do not truncate to fit.
    require(len(text) < 10000, "evidence_limit")
    require(
        len(text) >= 400
        and not invalid_text(text)
        and re.search(r"[.!?][”’\")]*$", text)
        and not doc.select("a[rel~=next]")
        and not re.search(
            r"read (?:more|the full)|see (?:the )?attached|continued on|contact details|\S+@\S+|switchboard",
            text,
            re.I,
        ),
        "incomplete",
    )
    content_id = meta(doc, "govuk:content-id")
    require(re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", content_id), "identity")
    return Release(
        source=SOURCE,
        source_id=match[1],
        url=url,
        title=title,
        body=text,
        author=author,
        published_at=published,
        language="en",
        market="macro",
        extra={
            "original_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "html_sha256": hashlib.sha256(raw).hexdigest(),
            "page": url,
            "issued": published.isoformat(),
            "headline": title,
            "origin": author,
            "origin_url": author_url,
            "licence": OGL,
            "content_id": content_id,
            "paragraphs": len(parts) + 1,
            "parser": "govuk_press_v1",
        },
    )


def collect(read, known, now, deferred):
    rows = []
    stats = {"checked": 0, "held": {}}
    try:
        items = entries(read(FEED), now, stats)
        stats["candidates"] = len(items)
        old = known(list(items))
        for key, (updated, url, title) in sorted(
            items.items(), key=lambda item: item[1][0], reverse=True
        ):
            if key in old or key in deferred or key in stats["held"]:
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
                row = parse(raw, url, title, updated, now)
                rows.append(row)
            except Hold as exc:
                stats["held"][key] = str(exc)
                if str(exc) in {"access", "policy", "restriction"}:
                    raise
    except Hold as exc:
        stats["stop"] = str(exc)
    return rows, stats


def without_repeats(db, rows, stats):
    """A changed URL must not turn the same official document into independent evidence."""
    if not rows:
        return []
    extra = NewsArticle.engagement["extra"]
    identifier = extra["content_id"].as_string()
    digest = extra["original_sha256"].as_string()
    existing = db.execute(
        select(identifier, digest).where(
            NewsArticle.source == SOURCE,
            or_(
                identifier.in_([r.extra["content_id"] for r in rows]),
                digest.in_([r.extra["original_sha256"] for r in rows]),
            ),
        )
    ).all()
    ids = {key for key, _ in existing}
    hashes = {sha for _, sha in existing}
    fresh = []
    for row in rows:
        key = row.extra["content_id"]
        sha = row.extra["original_sha256"]
        if key in ids or sha in hashes:
            stats["held"][row.source_id] = "repeat_text" if sha in hashes else "version_conflict"
            continue
        ids.add(key)
        hashes.add(sha)
        fresh.append(row)
    return fresh
