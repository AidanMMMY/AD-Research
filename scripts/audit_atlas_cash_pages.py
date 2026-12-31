"""Recheck the FY2025 peer cash-flow transcriptions. No DB, network, OCR or publication.

Run python -m scripts.audit_atlas_cash_pages to replay arithmetic and catalogue joins.
Use --snapshot-stdin with the original SNAP + PNG bundle to check the reviewed pixels.
"""

import argparse
import base64
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "app" / "services"
MAX_SNAPSHOT = 2 * 1024**2
SCOPE = {
    "as_of": "2026-12-26T21:29:00+08:00",
    "year": 2025,
    "scope": "合并",
    "currency": "CNY",
    "unit": "元",
}


@dataclass(frozen=True)
class Review:
    code: str
    title: str
    report_id: int
    announcement: str
    date: str
    digest: str
    header: int
    page_images: tuple[str, ...]
    # Amount pairs are current, comparative. Omit blank cells, preserve printed signs.
    inflows: dict[str, tuple[str, str]]
    outflows: dict[str, tuple[str, str]]
    incoming: tuple[str, str]
    paid: tuple[str, str]
    net: tuple[str, str]

    @property
    def end(self):
        return self.header + len(self.page_images) - 1


REVIEWS = (
    Review(
        "600779.SH",
        "水井坊2025年年度报告",
        37843,
        "1225259544",
        "2026-04-30",
        "e4e0e9a8fa33924cd7318aa1bbd181305490d4932af9a2cd0a8c94f4f4098cb8",
        82,
        ("4318f8de116a91e8ef9a2c2a41685d0e7d6679af742687ec591dc3eaf37538ec",),
        {
            "sales_receipts": ("3227638394.77", "5347648317.58"),
            "tax_refunds": ("1397182.11", "3448133.19"),
            "other_receipts": ("90264552.14", "105555538.88"),
        },
        {
            "purchases": ("1378373133.48", "1123877290.97"),
            "employees": ("599780319.76", "561166150.79"),
            "tax_paid": ("1090586103.97", "1777748093.19"),
            "other_paid": ("874869598.54", "1250241662.49"),
        },
        ("3319300129.02", "5456651989.65"),
        ("3943609155.75", "4713033197.44"),
        ("-624309026.73", "743618792.21"),
    ),
    Review(
        "603369.SH",
        "江苏今世缘酒业股份有限公司2025年年度报告",
        79174,
        "1225245218",
        "2026-04-29",
        "837871f1ce9300beec0e3de41a72ba5439f53acf8193ae7927e5901baf24db5f",
        63,
        ("a4a02d3608ebde105c7ff6ad3079804495ab4fe4c645bd88322736d2125d03e4",),
        {
            "sales_receipts": ("11382804133.14", "12274204648.25"),
            "interest_fees": ("1058.55", "2448.39"),
            "other_receipts": ("640506886.63", "277755025.49"),
        },
        {
            "purchases": ("3994007139.65", "3083896790.35"),
            "customer_loans_net_increase": ("-1566664.36", "-2589320.22"),
            "employees": ("896686784.62", "869515948.98"),
            "tax_paid": ("3555040865.04", "3858074895.33"),
            "other_paid": ("2070985343.21", "1876348317.66"),
        },
        ("12023312078.32", "12551962122.13"),
        ("10515153468.16", "9685246632.10"),
        ("1508158610.16", "2866715490.03"),
    ),
    Review(
        "603589.SH",
        "安徽口子酒业股份有限公司2025年年度报告",
        84113,
        "1225145285",
        "2026-04-23",
        "9b1d7688b2467ea3b890cee8385f1dadf3a3a8b13d7d45644b297bf51d10d407",
        80,
        (
            "aae18d95627bcdb57b212ce5851d232820b56e88cfbc60bc2210bef038597d9d",
            "1d34733bc54840c3ac510bda70cdacacea33526716ccaf725e0f77cfac3276ca",
        ),
        {
            "sales_receipts": ("4028708873.34", "6446060457.95"),
            "other_receipts": ("47742809.70", "8306735.44"),
        },
        {
            "purchases": ("1486732431.52", "1808142437.60"),
            "employees": ("510557056.25", "511601309.11"),
            "tax_paid": ("1585065863.19", "2001757795.80"),
            "other_paid": ("710271368.33", "673616378.82"),
        },
        ("4076451683.04", "6454367193.39"),
        ("4292626719.29", "4995117921.33"),
        ("-216175036.25", "1459249272.06"),
    ),
)


def _pair(pair):
    if len(pair) != 2 or any(not re.fullmatch(r"-?[0-9]+\.[0-9]{2}", v) for v in pair):
        raise ValueError("precision_or_period")
    return tuple(map(Decimal, pair))


def reconcile(review: Review, candidate: dict | None = None):
    """Compare the two *gross* amounts as well as the net to catch offsetting errors."""
    for group, subtotal in ((review.inflows, review.incoming), (review.outflows, review.paid)):
        values = [_pair(pair) for pair in group.values()]
        if tuple(sum(col) for col in zip(*values, strict=True)) != _pair(subtotal):
            raise ValueError("component_sum")
    if any(
        a - b != net
        for a, b, net in zip(*map(_pair, (review.incoming, review.paid, review.net)), strict=True)
    ):
        raise ValueError("net")
    if candidate is not None:
        if (candidate["header"], candidate["end"]) != (review.header, review.end):
            raise ValueError("page")
        for field in ("incoming", "paid", "net"):
            if candidate[field] != [f"{v:,.2f}" for v in _pair(getattr(review, field))]:
                raise ValueError("transcription_" + field)


def _single(rows, code):
    matches = [row for row in rows if row["symbol"] == code]
    if len(matches) != 1:
        raise ValueError("ambiguous_version")
    return matches[0]


def verify_identity(review, reference, atlas, snapshot=None):
    for item in (reference, atlas):
        if (item["announcement"], item["date"], item["sha256"]) != (
            review.announcement,
            review.date,
            review.digest,
        ):
            raise ValueError("edition")
    if (
        atlas["year"] != 2025
        or atlas["name"] != reference["name"]
        or reference["symbol"] != review.code
        or reference.get("unit_multiplier", 1) != 1
        or not 1 <= review.header <= review.end <= reference["pages"]
    ):
        raise ValueError("issuer_or_unit")
    link = f"https://static.cninfo.com.cn/finalpage/{review.date}/{review.announcement}.PDF"
    sources = [reference]
    if snapshot is not None:
        if any(snapshot[k] != v for k, v in SCOPE.items()):
            raise ValueError("scope")
        actual = _single(snapshot["companies"], review.code)
        if (
            actual["source"] != "cninfo"
            or actual["report_id"] != review.report_id
            or actual["url"] != link
            or actual["title"] != review.title
            or actual.get("unit_multiplier", 1) != 1
            or any(
                actual[k] != reference[k]
                for k in ("name", "announcement", "date", "sha256", "size", "pages")
            )
        ):
            raise ValueError("snapshot_edition")
        sources.append(actual)
    for item in sources:
        cell = item["cells"]["operating"]
        if (
            cell["table"] != "合并现金流量表"
            or cell["label"] != "经营活动产生的现金流量净额"
            or (cell["header"], cell["page"]) != (review.header, review.end)
            or (cell["current"], cell["prior"]) != review.net
        ):
            raise ValueError("cell")
    return [f"{link}#page={page}" for page in range(review.header, review.end + 1)]


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate_key")
    return result


def read_snapshot(data: bytes):
    """Check the existing internal SNAP/PNG export. Never emit the source bundle."""
    if len(data) > MAX_SNAPSHOT or not data.startswith(b"SNAP "):
        raise ValueError("snapshot")
    header, *images = data.splitlines()
    expected = {
        (r.code[:6], str(r.header + index)): digest
        for r in REVIEWS
        for index, digest in enumerate(r.page_images)
    }
    for image in images:
        code, page, encoded = image.decode("ascii").split()
        digest = hashlib.sha256(base64.b64decode(encoded, validate=True)).hexdigest()
        if expected.pop((code, page), None) != digest:
            raise ValueError("different_page")
    if expected:
        raise ValueError("missing_page")
    return json.loads(header[5:], object_pairs_hook=_unique)


def audit(bundle=None):
    snapshot = read_snapshot(bundle) if bundle is not None else None
    peers = json.loads((DATA / "filing_peers.json").read_text())
    atlas = json.loads((DATA / "atlas_verified.json").read_text())
    results = []
    for review in REVIEWS:
        peer = _single(peers, review.code)
        urls = verify_identity(review, peer, atlas[review.code], snapshot)
        reconcile(review)
        delta = {}
        for name, pair in (
            review.inflows
            | review.outflows
            | {"incoming": review.incoming, "paid": review.paid, "net": review.net}
        ).items():
            current, prior = _pair(pair)
            delta[name] = str(current - prior)
        results.append(
            {
                "symbol": review.code,
                "report_id": review.report_id,
                "announcement": review.announcement,
                "date": review.date,
                "pdf_sha256_expected": review.digest,
                "pages": urls,
                "sales_receipts_page": review.header,
                "remaining_lines_page": review.end,
                "populated_component_cells": 2 * (len(review.inflows) + len(review.outflows)),
                "current_minus_prior": delta,
            }
        )
    return SCOPE | {
        "snapshot_and_image_hashes_checked": snapshot is not None,
        "pdf_reopened": False,
        "publication_allowed": False,
        "reviews": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot-stdin", action="store_true")
    args = parser.parse_args()
    try:
        result = audit(sys.stdin.buffer.read(MAX_SNAPSHOT + 1) if args.snapshot_stdin else None)
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        parser.error("snapshot, edition, image or arithmetic mismatch")
    print(json.dumps(result, ensure_ascii=False, indent=2))
