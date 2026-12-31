"""Read-only keyset sample of unmodified articles; stdout is never article content."""

import argparse
import json
from collections import Counter, defaultdict

from sqlalchemy import select, text
from sqlalchemy.orm import load_only

from app.core.database import SessionLocal
from app.services.news._model_loader import NewsArticle as A
from app.services.news.acceptance import VERSION, classify


def audit(db, limit=500, before=None, source=None):
    if not 1 <= limit <= 2000:
        raise ValueError("limit must be between 1 and 2000")
    stmt = select(A).where(A.duplicate_of.is_(None))
    if source:
        stmt = stmt.where(A.source == source)
    if before:
        stmt = stmt.where(A.id < before)
    rows = db.scalars(
        stmt.options(
            load_only(
                A.id,
                A.source,
                A.engagement,
                A.url,
                A.title,
                A.body,
                A.summary,
                A.full_content,
                A.ai_cleanup_status,
                A.full_content_fetched_at,
            )
        )
        .order_by(A.id.desc())
        .limit(limit)
    )
    by_source = defaultdict(Counter)
    failures = []
    recorded = 0
    last = None
    for row in rows:
        last = row.id
        receipt = (
            (row.engagement or {}).get("reading_check")
            if isinstance(row.engagement, dict)
            else None
        )
        code = classify(row)
        if isinstance(receipt, dict) and receipt.get("v") == VERSION:
            recorded += 1
            if not row.full_content and receipt.get("last_failure"):
                code = receipt["last_failure"]
        by_source[row.source][code] += 1
        if code not in ("source_text", "page", "flash"):
            failures.append([row.id, row.source, code])
    return {
        "version": VERSION,
        "before_next": last,
        "recorded": recorded,
        "sample": sum(sum(v.values()) for v in by_source.values()),
        "sources": by_source,
        "nonpasses": failures,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=500)
    parser.add_argument("--before", type=int)
    parser.add_argument("--source")
    args = parser.parse_args()
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout='5s'"))
        print(json.dumps(audit(db, args.limit, args.before, args.source), ensure_ascii=False))


if __name__ == "__main__":
    main()
