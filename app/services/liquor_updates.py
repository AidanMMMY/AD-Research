"""Read-only updates for the three FY25 liquor cases. No private inputs or PDF parsing."""

import json
import re
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, defer

from app.models.cninfo_report import CninfoReport
from app.services.filing_changes import _source_url, title_year
from app.services.filing_evidence import REVISION
from app.services.filing_peers import CN, CUTOFF, SAMPLES, _verified

Q1 = json.loads(Path(__file__).with_name("liquor_q1.json").read_text())
_LIMIT = 24
_ISSUERS = {
    "600779.SH": ("水井坊", "四川水井坊股份有限公司"),
    "603369.SH": ("今世缘", "江苏今世缘酒业股份有限公司"),
    "603589.SH": ("口子窖", "安徽口子酒业股份有限公司"),
}


def _cn(dt: datetime):
    return dt.astimezone(CN) if dt.tzinfo else dt.replace(tzinfo=CN)


def _link(row):
    stamp = _cn(row.announcement_time).date()
    url = _source_url(row.adjunct_url or "")
    expected = f"https://static.cninfo.com.cn/finalpage/{stamp}/{row.announcement_id}.PDF"
    if url and url.lower() == expected.lower():
        return url
    return None


def _issuer(row):
    return (
        row.ts_code in _ISSUERS
        and row.source == "cninfo"
        and row.stock_code == row.ts_code[:6]
        and row.sec_code in (None, "", row.stock_code)
        and re.fullmatch(r"[0-9]{8,16}", row.announcement_id)
        and row.announcement_title.strip().startswith(_ISSUERS[row.ts_code])
    )


def checked_q1(row):
    """Recheck the exact original; callers must separately exclude competing versions."""
    sample = Q1.get(row.ts_code)
    if (
        not sample
        or not _issuer(row)
        or not row.is_periodic
        or row.adjunct_type != "q1"
        or title_year(row.announcement_title, "q1") != 2026
        or REVISION.search(row.announcement_title)
        or row.announcement_id != sample["announcement"]
        or _cn(row.announcement_time).date().isoformat() != sample["date"]
        or not row.created_at
        or not row.extracted_at
        or row.extraction_status != "extracted"
        or max(_cn(row.created_at), _cn(row.extracted_at)) > CUTOFF
        or not _link(row)
        or row.file_size not in (None, sample["size"])
        or not _verified(row, sample)
    ):
        return None
    cells = sample["cells"]
    for key, cell in cells.items():
        if Decimal(cell["current"]) - Decimal(cell["prior"]) != Decimal(cell["delta"]):
            return None
        header = sample["headers"][int(key != "revenue")]
        if cell["page"] not in (header, header + 1):
            return None
    for column in ("current", "prior"):
        if Decimal(cells["incoming"][column]) - Decimal(cells["paid"][column]) != Decimal(
            cells["net"][column]
        ):
            return None
    return sample


def _company(db, company, now):
    m = CninfoReport
    code = company["symbol"]
    rows = db.scalars(
        select(m)
        .where(
            m.ts_code == code,
            m.announcement_time >= datetime(2026, 1, 1, tzinfo=CN),
            m.announcement_time <= now,
            m.created_at <= now,
        )
        .options(defer(m.extracted_text), defer(m.raw_payload))
        .order_by(m.announcement_time.desc(), m.id.desc())
        .limit(_LIMIT + 1)
    ).all()
    limited = not rows or len(rows) > _LIMIT
    q1, records = [], []
    periods = {}
    for row in rows[:_LIMIT]:
        title = row.announcement_title
        if "摘要" in title or "英文" in title:
            continue
        revision = bool(REVISION.search(title) and re.search(r"年报|年度报告|季(?:度)?报", title))
        if title_year(title, "q1") == 2026 or (revision and re.search(r"2026年?第?[一1]季", title)):
            q1.append(row)
        if row.announcement_id in (company["announcement"], Q1[code]["announcement"]):
            continue
        year = title_year(title, row.adjunct_type)
        if not revision and (not row.is_periodic or not year or year < 2026):
            if row.is_periodic and not year:
                limited = True
            continue
        if not _issuer(row):
            limited = True
            continue
        disclosed = _cn(row.announcement_time)
        registered = _cn(row.created_at)
        # Late inventory, reprints and corrections are not independent events.
        period = year, row.adjunct_type
        repeated = bool(year and not revision and period in periods)
        if repeated:
            periods[period]["repeated"] = True
        records.append(
            {
                "announcement": row.announcement_id,
                "date": disclosed.date().isoformat(),
                "registered": registered.date().isoformat(),
                "title": title,
                "url": _link(row),
                "revision": revision,
                "repeated": repeated,
                "later": disclosed.date() > CUTOFF.date(),
                "late_entry": disclosed.date() <= CUTOFF.date() and registered > CUTOFF,
                "extracted": bool(
                    row.extracted_at
                    and _cn(row.extracted_at) <= now
                    and row.extraction_status == "extracted"
                ),
            }
        )
        if year and not revision:
            periods[period] = records[-1]
    sample = None
    if not limited and len(q1) == 1 and now >= CUTOFF:
        sample = checked_q1(q1[0])
    return {
        "symbol": code,
        "name": company["name"],
        "limited": limited,
        "records": records,
        "baseline": (sample | {"url": _link(q1[0])}) if sample else None,
    }


def liquor_updates(db: Session):
    now = datetime.now(CN)
    return {
        "checked_at": now.isoformat(),
        "cutoff": CUTOFF.isoformat(),
        "companies": [_company(db, company, now) for company in SAMPLES],
    }
