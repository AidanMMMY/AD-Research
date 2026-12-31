"""Small private, resumable validation of Sina's early public archive, never a live news import."""

import argparse
import fcntl
import hashlib
import html
import os
import re
import shutil
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo

import requests

HOST = "https://news.sina.com.cn"
INDEX = HOST + "/china/2000-1-1/index.shtml"
SEEDS = (
    HOST + "/china/2000-1-1/47774.html",
    HOST + "/2k/society/2000-1-1/47872.html",
    HOST + "/2k/china/2000-1-1/47768.html",
    HOST + "/c/164182.html",
)
PATH = re.compile(r"https://news\.sina\.com\.cn/(?:2k/)?[a-z]+/2000-1-1/[0-9]+\.html")
SH = ZoneInfo("Asia/Shanghai")
UA = "AlloyResearchArchive/1.0"


def links(index):
    found = dict.fromkeys(SEEDS)
    for ref in re.findall(r"""(?i)<a\s+[^>]*?href\s*=\s*["']?([^'"\s>]+)""", index):
        url = urljoin(INDEX, html.unescape(ref))
        if PATH.fullmatch(url):
            found[url] = None
    return list(found)


def plain(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def article(url, source):
    """Require an exact legacy dateline, one bounded story and complete paragraph sequence."""
    clean = re.sub(r"<!--.*?-->", "", source, flags=re.S)
    title = re.search(r"<title>([^<]+)</title>", clean, re.I)
    pattern = (
        r"www\.sina\.com\.cn\s+(2000年\d+月\d+日)\s*(\d{1,2}:\d\d)\s*</font>"
        r"\s*<font[^>]*>([^<>]{1,48})</font>\s*</center>\s*<p>\s*(.*?)"
        r"</p>\s*(?:<br\s*/?>\s*)?<center>"
    )
    boundaries = re.findall(pattern, clean, flags=re.I | re.S)
    if len(boundaries) != 1 or not title:
        return "template", None
    day, clock, publisher, body = boundaries[0]
    try:
        published = datetime.strptime(day + clock, "%Y年%m月%d日%H:%M").replace(tzinfo=SH)
    except ValueError:
        return "date", None
    if published.strftime("%m%d") != ("1231" if url == SEEDS[-1] else "0101"):
        return "date", None
    # The old template adds one empty paragraph after the story, sometimes with a related-links rail.
    rail = re.split(r"相关(?:报道|专题|论坛)[:：]\s*<a\s", body, maxsplit=1, flags=re.I)
    body = rail[0]
    last = body.lower().rfind("</p>")
    if (
        last < 0
        or plain(body[last + 4 :])
        or re.search(r"<(?!/?(?:font|p|br)\b)", body[last + 4 :], re.I)
    ):
        return "tail", None
    body = body[: last + 4]
    if re.search(r"登录后|付费|解锁全文|下[一]?页|<script|<iframe|<table|<img|<a\s", body, re.I):
        return "needs_review", None
    parts = re.findall(r"<p>\s*(.*?)</p>", body, flags=re.I | re.S)
    if len(parts) < 2 or len(parts) != len(re.findall(r"<p>", body, re.I)):
        return "paragraphs", None
    text = "\n".join(plain(x) for x in parts if plain(x))
    leftover = plain(re.sub(r"<p>\s*.*?</p>", "", body, flags=re.I | re.S))
    if leftover or not text.endswith(("。", "！", "？", "）", "”", "】", "!", "?")) or "�" in text:
        return "tail", None
    return "bounded", (plain(title[1]).split("_")[0], plain(publisher), published.isoformat(), text)


def get(url, rules):
    if rules and not rules.can_fetch(UA, url):
        return "robots", None
    with requests.get(
        url, headers={"User-Agent": UA}, timeout=(4, 10), stream=True, allow_redirects=False
    ) as r:
        if r.status_code != 200:
            return f"http_{r.status_code}", None
        data = bytearray()
        for block in r.iter_content(32768):
            data.extend(block)
            if len(data) > 1024 * 1024:
                return "size", None
        return "ok", bytes(data)


def run(root, limit):
    os.umask(0o077)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if (
        root.is_symlink()
        or root.stat().st_mode & 0o077
        or shutil.disk_usage(root).free < 2**30 * 10
    ):
        raise ValueError("private directory and disk headroom required")
    with (root / "lock").open("a") as lock, sqlite3.connect(root / "pilot.sqlite") as db:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        db.execute(
            """CREATE TABLE IF NOT EXISTS pilot(url TEXT PRIMARY KEY,state TEXT,
           checked TEXT,title TEXT,publisher TEXT,published TEXT,body TEXT,digest TEXT,source_hash TEXT)"""
        )
        db.execute("create table if not exists review_v1 as select * from pilot where 0")
        today = datetime.now(SH).date().isoformat()
        used = db.execute(
            "select count(*) from (select checked from pilot union all select checked from review_v1) where checked like ?",
            (today + "%",),
        ).fetchone()[0]
        limit = min(limit, 12 - used)
        if limit <= 0:
            return
        rp = RobotFileParser()
        status, data = get(HOST + "/robots.txt", None)
        if status not in {"ok", "http_404"}:
            raise RuntimeError(status)
        rp.parse((data or b"").decode("utf8", "replace").splitlines())
        delay = max(5, rp.crawl_delay(UA) or 0)
        time.sleep(delay)
        status, data = get(INDEX, rp)
        if not data:
            raise RuntimeError(status)
        queue = links(data.decode("gb18030", "replace"))
        print("Candidates", len(queue), flush=True)
        for url in queue:
            old = db.execute("select state from pilot where url=?", (url,)).fetchone()
            if old and (
                old[0] not in {"paragraphs", "needs_review"}
                or db.execute("select 1 from review_v1 where url=?", (url,)).fetchone()
            ):
                continue
            time.sleep(delay)
            try:
                status, raw = get(url, rp)
            except requests.RequestException:
                status, raw = "network", None
            item = None
            if raw:
                status, item = article(url, raw.decode("gb18030", "replace"))
            title, publisher, date, body = item or (None,) * 4
            digest = hashlib.sha256(body.encode()).hexdigest() if body else None
            if digest and db.execute("select 1 from pilot where digest=?", (digest,)).fetchone():
                status, body = "duplicate", None
            if old:
                db.execute("insert into review_v1 select * from pilot where url=?", (url,))
            db.execute(
                "insert or replace into pilot values(?,?,?,?,?,?,?,?,?)",
                (
                    url,
                    status,
                    datetime.now(SH).isoformat(),
                    title,
                    publisher,
                    date,
                    body,
                    digest,
                    hashlib.sha256(raw).hexdigest() if raw else None,
                ),
            )
            db.commit()
            print(url.rsplit("/", 1)[1], status, date, len(body or ""), flush=True)
            limit -= 1
            if (
                not limit
                or status in {"http_429", "http_403", "network", "robots"}
                or status.startswith("http_5")
            ):
                break
        print("Receipts", db.execute("select state,count(*) from pilot group by state").fetchall())


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--limit", type=int, choices=range(1, 13), default=4)
    options = p.parse_args()
    run(options.root, options.limit)
