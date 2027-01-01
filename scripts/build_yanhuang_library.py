"""Build a private, versioned page index. No network requests or database writes to the app."""

import argparse
import csv
import hashlib
import json
import os
import sqlite3
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import fitz

from app.services.yanhuang import normalize
from scripts.yanhuang_reprints import add_reprints


def build(source: Path, ocr: Path, target: Path, reprints: Path | None = None) -> None:
    target.mkdir(mode=0o700, parents=True, exist_ok=False)
    with (ROOT / "docs/product/20270102-yanhuang.csv").open() as stream:
        catalog = {x["year"] + "-" + x["issue"]: x for x in csv.DictReader(stream)}
    titles = {}
    for year in (2013, 2015, 2016):
        entries = json.loads((ROOT / f"web/src/pages/News/yanhuang{year}.json").read_text())
        for r in entries:
            if r.get("pdfPage"):
                key = (f"{year}-{r['issue']:02d}", r["pdfPage"])
                titles.setdefault(key, []).append(r["title"])
    hashes = []
    database = target / "pages.sqlite"
    db = sqlite3.connect(database)
    db.executescript("""
        CREATE TABLE issue(id TEXT PRIMARY KEY, pages INTEGER, readable INTEGER, ocr INTEGER);
        CREATE TABLE page(issue TEXT, n INTEGER, body TEXT, heading TEXT, PRIMARY KEY(issue,n));
        CREATE TABLE search(issue TEXT, n INTEGER, flat TEXT, PRIMARY KEY(issue,n)) WITHOUT ROWID;
    """)
    try:
        for file in sorted(source.glob("????-??.pdf")):
            key = file.stem
            row = catalog[key]
            raw = file.read_bytes()
            if (
                len(raw) != int(row["pdf_bytes"])
                or hashlib.sha1(raw).hexdigest() != row["archive_sha1"]
            ):
                raise ValueError(f"Wrong edition: {key}")
            hashes.append(f"{hashlib.sha256(raw).hexdigest()}  {file.name}")
            layer = ocr / f"{key}.ocr.json"
            with fitz.open(file) as doc:
                pages = (
                    json.loads(layer.read_text()) if layer.exists() else [p.get_text() for p in doc]
                )
                if not isinstance(pages, list) or len(pages) != len(doc) or not pages:
                    raise ValueError(f"Bad page count: {key}")
                if layer.exists() and any(p.get_text().strip() for p in doc):
                    raise ValueError(f"Unexpected OCR override: {key}")
            readable = 0
            for n, body in enumerate(pages, 1):
                if not isinstance(body, str):
                    raise ValueError(f"Invalid text: {key}/{n}")
                body = "".join(
                    c for c in body if c == "\n" or unicodedata.category(c) != "Cc"
                ).strip()
                flat = normalize(body)
                heading = " / ".join(titles.get((key, n), ()))
                db.execute("INSERT INTO page VALUES(?,?,?,?)", (key, n, body, heading))
                if flat:
                    db.execute("INSERT INTO search VALUES(?,?,?)", (key, n, flat))
                    readable += 1
            db.execute(
                "INSERT INTO issue VALUES(?,?,?,?)",
                (key, len(pages), readable, int(layer.exists())),
            )
        if not hashes:
            raise ValueError("Empty library")
        if reprints is not None:
            add_reprints(db, reprints)
        db.commit()
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("Invalid index")
        print(
            "issues/pages/searchable/scanned issues",
            db.execute("SELECT count(*),sum(pages),sum(readable),sum(ocr) FROM issue").fetchone(),
        )
    finally:
        db.close()
    hashes.append(f"{hashlib.sha256(database.read_bytes()).hexdigest()}  {database.name}")
    (target / "SHA256SUMS").write_text("\n".join(hashes) + "\n")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("ocr", type=Path, help="Local OCR sidecars, named YYYY-NN.ocr.json")
    parser.add_argument("target", type=Path, help="New private staging directory")
    parser.add_argument(
        "--reprints", type=Path, help="Directory of reviewed institutional HTML snapshots"
    )
    args = parser.parse_args()
    build(args.source, args.ocr, args.target, args.reprints)
