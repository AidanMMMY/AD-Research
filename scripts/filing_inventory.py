"""Dry-run only. Example: python -m scripts.filing_inventory 42 57

Private operational view. No unbounded scans, dispatch, upload or deletion.
"""

import argparse
import json
from collections import deque

from sqlalchemy import func, select, text

from app.core.database import SessionLocal
from app.models.cninfo_report import CninfoReport
from app.services.cninfo_report_service import _DEFAULT_PDF_DIR
from app.services.disclosure_refresh import priorities
from app.services.filing_evidence import identity, queue_for, read_evidence, retention


def plan(rows, limit, offset=0):
    """Preview weighted rotation. Do not connect this to the live download budget."""
    lanes = ("urgent", "priority", "urgent", "recent", "priority", "tail")
    queues = {name: deque() for name in lanes}
    seen = set()
    for row in rows:
        if row["queue"] != "source_review":
            continue
        key = (row["catalogue"]["source"], row["catalogue"]["id"])
        if key in seen:
            continue
        seen.add(key)
        queues[row["lane"]].append(row["report_id"])
    selected = []
    cursor = offset
    while len(selected) < limit and any(queues.values()):
        lane = lanes[cursor % len(lanes)]
        cursor += 1
        if queues[lane]:
            selected.append(queues[lane].popleft())
    return selected, cursor


def manifest(db, ids):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    this_year = datetime.now(ZoneInfo("Asia/Shanghai")).year
    important = priorities(db)
    m = CninfoReport
    output = []
    for rid in dict.fromkeys(ids):
        row = db.get(m, rid)
        if row is None:
            continue
        last = db.scalar(
            select(func.max(m.announcement_time)).where(
                m.ts_code == row.ts_code,
                m.adjunct_type == row.adjunct_type,
                m.is_periodic.is_(True),
            )
        )
        info, _ = read_evidence(_DEFAULT_PDF_DIR, row)
        focus = row.ts_code in important
        latest = not last or row.announcement_time >= last
        lane = (
            "urgent"
            if latest
            else "priority"
            if focus
            else "recent"
            if (info["title_year"] or 0) >= this_year - 1
            else "tail"
        )
        queue = queue_for(row, info)
        if info["title_year"] is None or info["title_year"] != row.fiscal_year:
            queue = "period_review"
        output.append(
            dict(
                report_id=row.id,
                catalogue=identity(row),
                evidence={k: v for k, v in info.items() if k != "cells"},
                lane=lane,
                queue=queue,
                **retention(row, info, priority=focus, latest=latest),
            )
        )
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ids", nargs="+", type=int)
    args = parser.parse_args()
    if len(args.ids) > 20:
        parser.error("maximum 20 reports per inspection")
    with SessionLocal() as session:
        session.execute(text("SET TRANSACTION READ ONLY"))
        session.execute(text("SET LOCAL statement_timeout='10s'"))
        print(json.dumps(manifest(session, args.ids), ensure_ascii=False, default=str))
