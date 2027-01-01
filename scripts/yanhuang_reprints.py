"""Validate individually reviewed institutional reprints, separate from issue facsimiles."""

import hashlib
import sqlite3
from pathlib import Path

from bs4 import BeautifulSoup

from app.services.yanhuang import normalize

# Pin the reviewed HTML. Do not silently index replacement text or a different edition.
SOURCES = {
    "2016-10": (
        "上",
        "2017-02-15",
        "31174512",
        "d3011696c743afffe425b66d848aac11280165421a9775eb1df82188046425d9",
    ),
    "2016-11": (
        "中",
        "2017-02-20",
        "31174513",
        "351efc2001e916da79ab58e65a5093671b194e448fcca3ece0620f9a10913a14",
    ),
    "2016-12": (
        "下",
        "2017-02-27",
        "31174514",
        "1c17e49c5778c3aa362a5ce6ab8ddd8f347568e7a66c19d200c0812ecd1c4b6e",
    ),
}


def add_reprints(db: sqlite3.Connection, directory: Path) -> None:
    db.execute("""CREATE TABLE reprint(
        id TEXT PRIMARY KEY, title TEXT, posted TEXT, source TEXT, digest TEXT, body TEXT, flat TEXT
    )""")
    for issue, (part, posted, ref, sha) in SOURCES.items():
        raw = (directory / (issue + ".html")).read_bytes()
        if hashlib.sha256(raw).hexdigest() != sha:
            raise ValueError(f"Review changed source for {issue}")
        title = f"揭穿《戚本禹回忆录》中的谎言（{part}）"
        url = f"https://www.dswxyjy.org.cn/n1/2019/0621/c428059-{ref}.html"
        doc = BeautifulSoup(raw.decode("gb18030"), "html.parser")
        (block,) = doc.select(".text_cont .TRS_PreAppend")
        paragraphs = [p.get_text().strip() for p in block.select("p")]
        body = "\n\n".join(p for p in paragraphs if p)
        flat = normalize(body)
        if (
            not body.startswith(title)
            or f"来源:《炎黄春秋》2016年第{issue[-2:]}期" not in flat[-32:]
            or not flat.endswith(("期)", "期"))
            or posted not in doc.select_one(".text_title").get_text()
            or flat != normalize(block.get_text())
            or block.select("img, video, audio, table, script, iframe, a")
            or len(flat) < 10000
        ):
            raise ValueError(f"Unverified article: {issue}")
        db.execute(
            "INSERT INTO reprint VALUES(?,?,?,?,?,?,?)",
            (issue, title, posted, url, sha, body, flat),
        )
