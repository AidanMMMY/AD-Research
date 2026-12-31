"""Point-in-time directory reconstruction for a small set of current issuers.

An agency's date is not a publication hour. The catalogue has no immutable history
of its underlying PDFs, so page-level readings are reserved for the current view.
"""

import re
from datetime import date, datetime
from decimal import Decimal

from app.services import atlas_depth as atlas
from app.services.atlas_depth_cash import EXTRA_ANNUAL
from app.services.filing_changes import title_year
from app.services.filing_evidence import REVISION

_KINDS = {"annual": "年报", "semi": "半年报", "q1": "一季报", "q3": "三季报"}
_AMENDED = re.compile(REVISION.pattern + "|撤回|重述|撤销|取消|作废")
# Reviewed in docs/product/20261230-evidence-next.md. The stored FY is off by one.
_HUAFENG = {
    "announcement": "1225240548",
    "date": "2026-04-29",
    "sha256": "7984e988b06ef8453e0da11b56a7b0f86737f6d8c40e774c2f389509e9345968",
    "headers": [8, 10],
    "cells": {
        "revenue": {"delta": "74155710.76", "page": 9},
        "net": {"delta": "-38880996.69", "page": 11},
    },
}


def _local(value):
    if not value:
        return None
    return value.astimezone(atlas._CN) if value.tzinfo else value.replace(tzinfo=atlas._CN)


def _q1(row, rows):
    if row.ts_code not in {"688200.SH", "600779.SH", "603369.SH", "603589.SH"}:
        return None
    contenders = [
        r
        for r in rows
        if title_year(r.announcement_title, "q1") == 2026
        or (
            _AMENDED.search(r.announcement_title)
            and re.search(r"第?[一1]季", r.announcement_title)
            and ("2026" in r.announcement_title or not re.search(r"20\d\d年", r.announcement_title))
        )
    ]
    if len(contenders) != 1 or contenders[0].id != row.id or len(rows) > atlas._VERSION_LIMIT:
        return None
    if row.ts_code != "688200.SH":
        from app.services.liquor_updates import checked_q1

        return checked_q1(row)
    if (
        row.announcement_id == _HUAFENG["announcement"]
        and atlas._date(row) == _HUAFENG["date"]
        and row.extraction_status == "extracted"
        and row.extracted_at
        and atlas._matches_pdf(row, _HUAFENG)
    ):
        return _HUAFENG
    return None


def _facts(row, rows, depth, sample, url):
    if row.announcement_id == sample["announcement"]:
        return None, [
            {
                "url": r["url"],
                "label": ("主营分项" if r["title"] == sample.get("title") else "经营现金流")
                + r["label"].split(" · ")[-1].removeprefix("PDF "),
            }
            for r in depth
            if r["basis"] == "verified" and r["url"].startswith(url + "#page=")
        ]
    if row.adjunct_type != "q1" or not (q1 := _q1(row, rows)):
        return None, []
    facts = []
    links = []
    for i, (key, label) in enumerate((("revenue", "营业收入"), ("net", "经营现金流净额"))):
        cell = q1["cells"][key]
        facts.append(f"{label} {Decimal(cell['delta']):+,.2f} 元")
        first, last = q1["headers"][i], cell["page"]
        page = str(first) if first == last else f"{first}–{last}"
        links.append(
            {
                "url": f"{url}#page={first}",
                "label": f"{'利润' if i==0 else '现金流量'}表第 {page} 页",
            }
        )
    return "同比增减额 · " + "，".join(facts) + "。合并口径，人民币，未经审计。", links


def _events(rows, sample, depth, cutoff, start, historical):
    for r in rows:
        first = _local(r.created_at)
        published = _local(r.announcement_time)
        if (
            r.source != "cninfo"
            or r.name != sample["name"]
            or r.stock_code != r.ts_code[:6]
            or r.sec_code not in (None, "", r.stock_code)
            or not first
            or not published
            or max(first, published) > cutoff
            or published.date() < start
            or not re.fullmatch("[0-9]{1,20}", r.announcement_id)
        ):
            continue
        title = r.announcement_title
        if re.search("摘要|英文", title):
            continue
        revision = bool(_AMENDED.search(title))
        year = title_year(title, r.adjunct_type)
        if not (year and r.is_periodic) and not (
            revision and re.search("年报|年度报告|季[度]?报告", title)
        ):
            continue
        if year:
            month, last = {"annual": (12, 31), "semi": (6, 30), "q1": (3, 31), "q3": (9, 30)}[
                r.adjunct_type
            ]
            if date(year, month, last) > published.date():
                continue
        updated = _local(r.updated_at)
        changed = historical and (not updated or updated > cutoff)
        extracted = _local(r.extracted_at)
        if (
            changed
            or r.extraction_status != "extracted"
            or not extracted
            or not first <= extracted <= cutoff
        ):
            extracted = None
        url = None if changed else atlas._link(r)
        fact, links = None, []
        if (
            not historical
            and year
            and url
            and not revision
            and (
                r.adjunct_type == "annual"
                or (r.adjunct_type == "q1" and year == 2026 and extracted)
            )
        ):
            fact, links = _facts(r, rows, depth, sample, url)
        yield {
            "announcement": r.announcement_id,
            "period": f"{year} {_KINDS[r.adjunct_type]}" if year and not changed else None,
            "title": None if changed else title,
            "published": published.date().isoformat(),
            "recorded_at": first.isoformat(),
            "available_on": max(first, published).date().isoformat(),
            "extracted_at": extracted.isoformat() if extracted else None,
            "edition": "unknown" if changed else ("revision" if revision else "filing"),
            "url": url,
            "fact": fact,
            "pages": links,
        }


def disclosures(db, code: str, cutoff: datetime, *, historical: bool):
    sample = atlas._VERIFIED.get(code) or EXTRA_ANNUAL.get(code)
    if not sample:
        return ([] if historical else atlas.depth(db, code)), None
    rows = atlas._catalogue(db, code, versions=True, cutoff=cutoff if historical else None)
    depth = [] if historical else atlas._cn(db, code, rows=rows)
    month = cutoff.year * 12 + cutoff.month - 1 - 23
    start = date(month // 12, month % 12 + 1, 1)
    events = list(_events(rows, sample, depth, cutoff, start, historical))
    # Same-day disclosures have no reliable intraday ordering.
    events.sort(key=lambda e: (e["published"], e["announcement"]), reverse=True)
    return depth, {
        "as_of": cutoff.isoformat(),
        "historical": historical,
        "start": start.isoformat(),
        "events": events[:20],
        "limited": len(rows) > atlas._VERSION_LIMIT or len(events) > 20,
    }
