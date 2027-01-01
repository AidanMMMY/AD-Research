"""Rebuild the finding aid from a local 2015 issue 12 PDF. No network or body export."""

import argparse
import csv
import hashlib
import json
import re
from pathlib import Path

import fitz

ROOT = Path(__file__).resolve().parents[1]


def index_pdf(path: Path) -> list[dict]:
    with (ROOT / "docs/product/20270102-yanhuang.csv").open() as manifest:
        record = next(
            row
            for row in csv.DictReader(manifest)
            if row["year"] == "2015" and row["issue"] == "12"
        )
    if hashlib.sha1(path.read_bytes()).hexdigest() != record["archive_sha1"]:
        raise ValueError("Unexpected source edition")
    rows = []
    with fitz.open(path) as pdf:
        for page in range(92, 96):
            text = pdf[page - 1].get_text().split("期·页", 1)[1]
            text = re.sub(r"标\s*题\s*作\s*者\s*期·页|【[^】]*】", "", text)
            start = 0
            for match in re.finditer(r"(\d+) *·(\d+)\s*$", text, re.M):
                entry = re.sub(r"\s", "", text[start : match.start()])
                start = match.end()
                title, credit = re.split("…+", entry)
                issue, printed = map(int, match.groups())
                if not title or not 1 <= issue <= 12 or not 1 <= printed <= 96:
                    raise ValueError("Unrecognised entry")
                row = {
                    "issue": issue,
                    "printed": printed,
                    "title": title,
                    "credit": credit,
                    "toc": page,
                }
                if issue == 12:
                    original = pdf[printed + 1].get_text()
                    heading = re.sub(r"\W", "", title.split("——")[0])
                    if heading not in re.sub(r"\W", "", original) or not re.search(
                        rf"(?<!\d){printed}\s*$", original
                    ):
                        raise ValueError(f"Check printed page {printed}")
                    row["pdfPage"] = printed + 2
                rows.append(row)
    if (
        len({(r["issue"], r["title"], r["printed"]) for r in rows}) != 291
        or len(rows) != 291
        or sum("pdfPage" in r for r in rows) != 23
    ):
        raise ValueError("Unexpected change in annual contents")
    return sorted(rows, key=lambda r: (r["issue"], r["printed"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    print(json.dumps(index_pdf(parser.parse_args().pdf), ensure_ascii=False, indent=2))
