"""Read-only coverage by independently observed disclosure, never an acquisition job.
Run from project root with python -m scripts.filing_coverage [YYYY-MM-DD].
"""

import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app.core.database import SessionLocal
from app.services.filing_changes import title_year


def measure(db, asof):
    """Use only statement dates already public at asof. Missing evidence is unknown."""
    params = {"asof": asof, "since": asof.replace(year=asof.year - 2, month=1, day=1)}
    ref = defaultdict(set)
    for table in ("stock_income", "stock_balance_sheet"):
        for code, end in db.execute(
            text(f"""
            SELECT DISTINCT s.stock_code,s.end_date FROM {table} s
            JOIN etf_info e ON s.stock_code=e.code
            WHERE end_date BETWEEN :since AND :asof AND ann_date BETWEEN end_date AND :asof
            AND e.code ~ '^[0-9]{{6}}[.](SH|SZ|BJ)$' AND e.instrument_type='STOCK'
            AND (e.list_date IS NULL OR e.list_date<=ann_date)
            AND (e.delist_date IS NULL OR e.delist_date>=ann_date)
        """),
            params,
        ):
            kind = {(3, 31): "q1", (6, 30): "semi", (9, 30): "q3", (12, 31): "annual"}.get(
                (end.month, end.day)
            )
            if kind:
                ref[end.year, kind].add(code)
    reports = defaultdict(lambda: defaultdict(set))
    totals = defaultdict(Counter)
    skipped = Counter()
    rows = db.execute(
        text("""
        SELECT ts_code,adjunct_type,fiscal_year,announcement_title,extraction_status,
           file_path IS NOT NULL,extracted_text IS NOT NULL
        FROM cninfo_reports WHERE is_periodic
          AND announcement_time < ((CAST(:asof AS date)+1)::timestamp AT TIME ZONE 'Asia/Shanghai')
    """),
        params,
    )
    for code, kind, year, title, status, linked, stored in rows:
        actual = title_year(title, kind)
        if not actual:
            skipped["excluded_or_unresolved"] += 1
            continue
        if not params["since"].year <= actual <= asof.year:
            continue
        key = (actual, kind)
        cc = totals[key]
        cc["period_mismatch"] += int(actual != year)
        group = reports[key]
        name = "revision" if re.search("更正|修订|更新|修正|补充", title) else "original"
        cc[name + "_rows"] += 1
        group[name].add(code)
        has_text = status == "extracted" and stored
        if has_text:
            group[name + "_text"].add(code)
        if status == "pending":
            cc["pending_linked" if linked else "pending_unlinked"] += 1
        if has_text and not linked:
            cc["text_unlinked"] += 1
    out = []
    for key in sorted(ref.keys() | reports.keys()):
        group = reports[key]
        orig = group["original"]
        rev = group["revision"]
        have = group["original_text"]
        r = ref[key]
        out.append(
            dict(
                period=f"{key[0]}-{key[1]}",
                **totals[key],
                original_codes=len(orig),
                text_codes=len(have),
                revision_codes=len(rev),
                revision_text=len(group["revision_text"]),
                pairs=len(orig & rev),
                observed=len(r),
                matched=len(orig & r),
                matched_text=len(have & r),
                quality_verified=None,
            )
        )
    return {"asof": asof.isoformat(), "excluded": dict(skipped), "periods": out}


if __name__ == "__main__":
    now = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    day = datetime.strptime(sys.argv[1], "%Y-%m-%d").date() if len(sys.argv) > 1 else now
    with SessionLocal() as session:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        session.execute(text("SET LOCAL statement_timeout='25s'"))
        print("COVERAGE", json.dumps(measure(session, day)))
