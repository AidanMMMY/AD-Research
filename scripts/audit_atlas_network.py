"""Inspect current company-page leads only. Run from the application root.

Reads bounded SQL in one read-only snapshot. No private tables, outbound calls,
raw text, issuer facts or independent-source claims in the output.
"""

import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

# Each topic must be present in the specified issuer's existing atlas record.
# Matching the name AND topic in one sentence is still only a reading lead.
TOPICS = {
    "NVDA.US": ("图形处理器", r"英伟达|輝達|英偉達|\bnvidia\b", r"图形处理器|显卡|\bgpus?\b"),
    "MSFT.US": ("Azure", r"微软|微軟|\bmicrosoft\b", r"\bazure\b"),
    "TSLA.US": (
        "汽车工业",
        r"特斯拉|\btesla\b",
        r"汽车|电动车|電動車|\b(?:cars?|vehicles?|evs?|voitures?|véhicules?)\b",
    ),
    "AAPL.US": ("AirPods", r"苹果公司|\bapple inc\b", r"\bairpods\b"),
    "600276.SH": ("肿瘤", "恒瑞医药", "肿瘤|抗癌"),
    "688981.SH": ("晶圆", "中芯国际", "晶圆|晶圓"),
    "002594.SZ": ("汽车", "比亚迪", "汽车|电动车"),
    "300750.SZ": ("动力电池", "宁德时代", "动力电池"),
    "000333.SZ": ("智能家居", "美的集团", "智能家居"),
    "000977.SZ": ("服务器", "浪潮信息", "服务器"),
    "600690.SH": ("电冰箱", "海尔智家", "电冰箱|冰箱"),
}
AFFILIATE = re.compile(
    r"子公司|母公司|控股股东|集团旗下|关联公司|比亚迪电子|比亚迪集团|subsidiary|parent company|filiale",
    re.I,
)


def material(row):
    title = row["title"].strip()
    full = (row.get("full_content") or "").strip()
    body = (row.get("body") or "").strip()
    if row.get("ai_cleanup_status") == "failed" or full == title:
        full = ""
    if body == title:
        body = ""
    level = "full_field" if full else "feed_text" if body else "title_only"
    return level, title, full or body


def classify(code, row):
    level, title, passage = material(row)
    _, issuer, topic = TOPICS[code]
    result = "no_same_sentence"
    for part in (title, passage):
        for sentence in re.split(r"[。！？!?；;\n]|\.\s+", part):
            if not re.search(issuer, sentence, re.I) or not re.search(topic, sentence, re.I):
                continue
            if AFFILIATE.search(sentence):
                return level, "affiliate_hold"
            result = "reading_lead" if part != title else "headline_lead"
    return level, result


def summarize(code, rows, url_key):
    seen, sources, hosts = set(), set(), set()
    previous = []
    details = []
    for row in rows:
        url = url_key(row["url"])
        host = url[0].removeprefix("www.") if url else None
        title = " ".join(unicodedata.normalize("NFKC", row["title"]).casefold().split())
        keys = {("title", title)}
        if url and (url[2] not in ("", "/") or url[3] or url[4]):
            keys.add(("url", url))
        if row.get("content_hash") and len((row.get("body") or "").strip()) >= 100:
            keys.add(("hash", row["content_hash"]))
        level, match = classify(code, row)
        # One common passage can be a quotation, boilerplate or a wire copy.
        # Flag it for inspection without assigning authorship or merging articles.
        text = re.sub(r"\s+", "", material(row)[2]).casefold()
        shared = next(
            (
                i
                for i, other in previous
                if any(text[j : j + 80] in other for j in range(0, len(text) - 79, 20))
            ),
            None,
        )
        previous.append((row["id"], text))
        if seen & keys:
            origin = "possible_copy"
        elif shared is not None:
            origin = "shared_passage"
        elif row["source"] in sources or (host and host in hosts):
            origin = "same_channel"
        elif not host:
            origin = "unknown"
        else:
            origin = "channel_only"
        sources.add(row["source"])
        if host:
            hosts.add(host)
        seen.update(keys)
        details.append(
            {
                "id": row["id"],
                "language": row["language"] or "und",
                "source": row["source"],
                "level": level,
                "match": match,
                "origin": origin,
                "shared_with": shared,
            }
        )
    return details


def identity(code, name, cn, us, ciks):
    if not name:
        return None
    topic = TOPICS[code][0]
    if code.endswith(".US"):
        row = us.get(code, {})
        cik = row.get("cik")
        if (
            row.get("name") == name
            and cik
            and ciks.get(code[:-3], {}).get("cik") == cik
            and sum(item["cik"] == cik for item in ciks.values()) == 1
            and sum(item["cik"] == cik for item in us.values()) == 1
            and topic in row["fields"] + row["products"]
        ):
            return {"cik": cik, "topic": topic}
    else:
        row = cn.get(code, {})
        if row.get("name") == name and topic in row["title"]:
            return {"announcement": row["announcement"], "page": row["page"], "topic": topic}
    return None


def audit():
    from sqlalchemy import text

    from app.core.database import SessionLocal
    from app.services.atlas_signals import signals
    from app.services.news.ai_chain import _url_key

    def read(path):
        return json.loads(Path(path).read_text())

    cn = read("app/services/atlas_verified.json")
    us = read("app/services/atlas_us.json")["items"]
    ciks = read("app/data/static/sec_tickers.json")["tickers"]
    out = {}
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout='3s'"))
        stamp = db.scalar(text("select current_timestamp"))
        for code in TOPICS:
            name = db.scalar(text("select name from etf_info where code=:code"), {"code": code})
            evidence = identity(code, name, cn, us, ciks)
            if not evidence:
                out[code] = {"state": "identity_hold"}
                continue
            basis = {item["id"]: (item["basis"], item["date"]) for item in signals(db, code, name)}
            ids = list(basis)
            rows = (
                db.execute(
                    text("""
               SELECT id,title,source,url,language,content_hash,left(body,800) AS body,
                      left(full_content,2000) AS full_content,ai_cleanup_status
               FROM news_article WHERE id=ANY(:ids)
               ORDER BY published_at DESC,id DESC
            """),
                    {"ids": ids},
                ).mappings()
                if ids
                else []
            )
            details = summarize(code, rows, _url_key)
            for item in details:
                item["issuer_basis"], item["published"] = basis[item["id"]]
            out[code] = {"topic_basis": evidence, "rows": details}
    links = [r for group in out.values() for r in group.get("rows", [])]
    return {
        "at": stamp.isoformat(),
        "links": len(links),
        "distinct_ids": len({r["id"] for r in links}),
        "counts": {
            key: Counter(r[key] for r in links) for key in ("level", "match", "origin", "language")
        },
        "companies": out,
    }


if __name__ == "__main__":
    print(json.dumps(audit(), ensure_ascii=False))
