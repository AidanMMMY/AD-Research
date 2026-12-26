"""Point-in-time corporate disclosure cross-checks. Never allocate group totals to a market."""

import re
from datetime import timedelta

from sqlalchemy import select

from app.models.cninfo_report import CninfoReport as Filing

ISSUERS = {
    "比亚迪": "002594.SZ",
    "长城汽车": "601633.SH",
    "上汽集团": "600104.SH",
    "宁德时代": "300750.SZ",
    "国轩高科": "002074.SZ",
    "亿纬锂能": "300014.SZ",
    "隆基绿能": "601012.SH",
    "阳光电源": "300274.SZ",
}


def attach_filings(db, topics, end):
    names = {t["subject"] for t in topics} & ISSUERS.keys()
    if not names:
        return
    rows = db.execute(
        select(
            Filing.ts_code,
            Filing.announcement_title,
            Filing.announcement_time,
            Filing.fiscal_year,
            Filing.announcement_id,
        )
        .where(
            Filing.ts_code.in_([ISSUERS[name] for name in names]),
            Filing.is_periodic.is_(True),
            Filing.announcement_time < end,
            Filing.announcement_time >= end - timedelta(days=370),
            Filing.created_at < end,
            Filing.updated_at < end,
        )
        .order_by(Filing.announcement_time.desc(), Filing.id.desc())
    )
    filings = {}
    for row in rows:
        title = row.announcement_title
        if "摘要" in title or row.ts_code in filings:
            continue
        year = re.search(r"(20[0-9]{2})年", title)
        valid = year is not None and int(year[1]) == row.fiscal_year
        filings[row.ts_code] = {
            "title": title,
            "id": row.announcement_id,
            "consistent": valid,
            "day": (row.announcement_time + timedelta(hours=8)).date().isoformat(),
            "year": row.fiscal_year,
        }
    for t in topics:
        symbol = ISSUERS.get(t["subject"])
        if symbol:
            t["symbol"] = symbol
            t["filing"] = filings.get(symbol)
