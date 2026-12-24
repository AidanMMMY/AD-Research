"""Preview or import a single official Q3 disclosure into cninfo_reports."""

import argparse
import json
import sys

import requests
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import SessionLocal
from app.data.providers.exchange_provider import ExchangeProvider
from app.services.exchange_q3 import inspect_q3, reconcile_q3


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ts_code")
    parser.add_argument("year", type=int)
    parser.add_argument("--url")
    parser.add_argument("--title")
    parser.add_argument("--extract", action="store_true", help="Download and verify PDF text")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-db", action="store_true", help="Read-only duplicate check")
    mode.add_argument("--apply", action="store_true", help="Write verified results")
    args = parser.parse_args()
    try:
        with requests.Session() as session:
            candidate = inspect_q3(
                ExchangeProvider(session),
                args.ts_code,
                args.year,
                url=args.url,
                title=args.title,
                extract=args.extract,
            )
        result = {
            "ts_code": candidate.ts_code,
            "title": candidate.announcement_title,
            "date": candidate.announcement_time.date().isoformat(),
            "source": candidate.source,
            "id": candidate.announcement_id,
            "url": candidate.adjunct_url,
            "status": candidate.extraction_status,
            "text_chars": len(candidate.extracted_text or ""),
            "action": "preview",
        }
        if args.check_db or args.apply:
            with SessionLocal() as db:
                result["action"] = reconcile_q3(db, candidate, apply=args.apply)
                if args.apply:
                    db.commit()
        print(json.dumps(result, ensure_ascii=False))
    except (ValueError, requests.RequestException) as exc:
        print(f"核对失败，未写入。{exc}", file=sys.stderr)
        return 1
    except SQLAlchemyError as exc:
        print(f"数据库操作未确认，请重新核对。{type(exc).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
