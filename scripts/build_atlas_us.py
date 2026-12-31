"""Build an offline, reviewable CC0 topic snapshot; no provider requests or DB writes.

See docs/product/business-atlas.md for SPARQL inputs. Output goes to stdout.
"""

import argparse
import csv
import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from datetime import date
from pathlib import Path

from opencc import OpenCC

ROOT = Path(__file__).resolve().parents[1]
END = re.compile(r"(?:plc|holdings|group|corporation|company|incorporated|corp|inc|ltd|nv|ag|sa)+$")
ALIASES = {
    "HRL": "Hormel",
    "SJM": "The J.M. Smucker Company",
    "MGM": "MGM Resorts International",
    "CHRW": "C. H. Robinson Worldwide",
    "CTSH": "Cognizant Technology Solutions",
    "HOOD": "Robinhood",
    "MAA": "MAA",
    "CI": "The Cigna Group",
    "AMD": "AMD",
    "ADP": "ADP",
    "ON": "onsemi",
    "KO": "The Coca-Cola Company",
    "DIS": "The Walt Disney Company",
    "HD": "The Home Depot",
    "HSY": "The Hershey Company",
    "DPZ": "Domino's Pizza",
    "HON": "Honeywell",
    "GOOG": "Alphabet Inc.",
    "GOOGL": "Alphabet Inc.",
    "FOXA": "Fox Corporation",
    "FOX": "Fox Corporation",
    "NWSA": "News Corp",
    "NWS": "News Corp",
    "KKR": "Kohlberg Kravis Roberts",
    "COO": "The Cooper Companies",
    "LHX": "L3Harris Technologies",
    "DLR": "Digital Realty Trust",
    "ODFL": "Old Dominion Freight Line",
    "ORLY": "O'Reilly Auto Parts",
}


def name_key(x):
    x = unicodedata.normalize("NFKD", x).casefold().replace("&", "and")
    return END.sub("", re.sub("[^a-z0-9]", "", x))


def rows(path):
    return [
        {k: v["value"] for k, v in row.items()}
        for row in json.loads(path.read_text())["results"]["bindings"]
    ]


def build(companies, directory, facts, relations, local, extra=()):
    by_code = defaultdict(list)
    for row in companies:
        by_code[row["Symbol"]].append(row)
    # Secondary lookup by CIK only when there is one known share class and
    # one matching identity. Never use it to override a rejected symbol link.
    by_cik = defaultdict(list)
    for entries in by_code.values():
        for row in entries:
            by_cik[row["CIK"].zfill(10)].append(row["Symbol"])
    primary = {f["ticker"] for f in facts}
    more = []
    for row in extra:
        syms = by_cik[row["cik"].zfill(10)]
        if len(syms) == 1 and syms[0] not in primary:
            more.append({**row, "ticker": syms[0]})
    matches = defaultdict(list)
    cc = OpenCC("t2s")
    for f in [*facts, *more]:
        sym = f["ticker"]
        code = sym + ".US"
        if code not in directory or len(by_code[sym]) != 1:
            continue
        source = by_code[sym][0]
        name = directory[code][1]
        if not name_key(name) or name_key(name) != name_key(source["Security"]):
            continue
        if not re.fullmatch("[0-9]{1,10}", f["cik"]) or not int(f["cik"]):
            continue
        cik = f["cik"].zfill(10)
        if source["CIK"].zfill(10) != cik or local.get(sym, {}).get("cik", cik) != cik:
            continue
        if not re.fullmatch(r"https?://www\.wikidata\.org/entity/Q[0-9]+", f["firm"]):
            continue
        matches[code].append((name, cik, f))
    labels = defaultdict(lambda: defaultdict(set))
    for row in relations:
        label = cc.convert(row.get("zh", row["en"])).strip()
        if (
            label not in {"国际标准行业分类", ""}
            and len(label) <= 45
            and not re.search(r"[@<>\r\n]|://|www\.", label)
        ):
            labels[row["firm"]][row["t"].split("/")[-1]].add(label)
    out = {}
    for code, group in sorted(matches.items()):
        if len(group) != 1:
            continue
        name, cik, f = group[0]
        if name_key(name) != name_key(f["name"]) and f["name"] != ALIASES.get(code[:-3]):
            continue
        if re.search(
            r"defunct|acquired|former|merged|obsolete|until [12][0-9]{3}|已停业|已结业|曾经|已被|曾是|已解散",
            cc.convert(f["desc"] + f.get("chinese", "")),
            re.I,
        ):
            continue
        fields = labels[f["firm"]]
        desc = cc.convert(f.get("chinese", "")).strip()
        # A generic two-character description like 公司 has no business content.
        # This source's translated description names a regional entity of
        # the issuer. Use only the matching parent record's English description.
        regional = f["firm"].endswith("/Q1197548") and desc == "美光记忆体台湾"
        if len(desc) < 4 or "世界领先" in desc or regional:
            desc = f["desc"].strip()
        if not 4 <= len(desc) <= 160 or re.search(r"[@<>\r\n]|://|www\.", desc):
            continue
        out[code] = {
            "name": name,
            "cik": cik,
            "id": f["firm"].split("/")[-1],
            "description": desc,
            "fields": sorted(fields["P452"])[:5],
            "products": sorted(fields["P1056"])[:6],
        }
    return out


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for field in ("roster", "entities", "topics"):
        cli.add_argument(field, type=Path)
    cli.add_argument("as_of", type=date.fromisoformat)
    cli.add_argument("--extra", type=Path)
    args = cli.parse_args()
    inputs = [args.roster, args.entities, args.topics]
    if args.extra:
        inputs.append(args.extra)
    with args.roster.open(encoding="utf-8-sig") as handle:
        result = build(
            csv.DictReader(handle),
            json.loads((ROOT / "app/services/venue_snapshot.json").read_text())["stocks"],
            rows(args.entities),
            rows(args.topics),
            json.loads((ROOT / "app/data/static/sec_tickers.json").read_text())["tickers"],
            rows(args.extra) if args.extra else [],
        )
    if not result:
        raise SystemExit("no matched records")
    print(
        json.dumps(
            {
                "as_of": args.as_of.isoformat(),
                "sha256": [hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs],
                "items": result,
            },
            ensure_ascii=False,
            indent=1,
        )
    )
