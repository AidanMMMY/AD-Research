"""Check issue identity, heading and printed folio locally. Outputs no article text."""

import argparse
import csv
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

import fitz

ROOT = Path(__file__).resolve().parents[1]


def clean(value: str) -> str:
    return re.sub(r"\W", "", value)


def verify(folder: Path, year: int = 2015) -> list[dict]:
    with (ROOT / "docs/product/20270102-yanhuang.csv").open() as manifest:
        hashes = {
            int(r["issue"]): r["archive_sha1"]
            for r in csv.DictReader(manifest)
            if r["year"] == str(year)
        }
    entries = json.loads((ROOT / f"web/src/pages/News/yanhuang{year}.json").read_text())
    result = []
    for issue in sorted(hashes):
        name = f"{year}-{issue:02}"
        source = folder / (name + ".pdf")
        state = "missing"
        folios = defaultdict(list)
        if source.is_file():
            state = "unexpected_copy"
            if hashlib.sha1(source.read_bytes()).hexdigest() == hashes[issue]:
                state = "check_heading"
                with fitz.open(source) as doc:
                    for n, page in enumerate(doc, 1):
                        raw = page.get_text()
                        folio = re.search(r"(?<!\d)(\d{1,2})\s*$", raw)
                        normal = clean(raw)
                        if folio and f"炎黄春秋{year}年第{issue}期" in normal[:30]:
                            folios[int(folio[1])].append((n, normal))
        for row in entries:
            if row["issue"] != issue:
                continue
            heading = clean(row["title"].split("——")[0])
            candidates = [page for page, s in folios[row["printed"]] if heading and heading in s]
            result.append(
                {
                    "issue": name,
                    "printed": row["printed"],
                    "title": row["title"],
                    "pdf_page": candidates[0] if len(candidates) == 1 else None,
                    "status": "heading_and_folio" if len(candidates) == 1 else state,
                }
            )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Local YYYY-NN.pdf directory")
    parser.add_argument("--year", type=int, choices=(2013, 2015, 2016), default=2015)
    args = parser.parse_args()
    print(json.dumps(verify(args.folder, args.year), ensure_ascii=False, indent=2))
