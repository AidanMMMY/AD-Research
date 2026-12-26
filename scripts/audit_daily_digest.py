"""Check the public issue, review evidence and delivery states without triggering jobs.

Run python -m scripts.audit_daily_digest [YYYY-MM-DD]. Counts only, no article,
account, recipient, prompt, free-form errors or model-generated text is emitted.
"""

import json
import sys
from collections import Counter
from datetime import date, datetime

from sqlalchemy import func, select, text

from app.core.database import SessionLocal
from app.models.digest import DailyDigest, ReportDelivery
from app.services.digest.collector import SHANGHAI
from app.services.digest.prompts import SECTIONS
from app.services.digest.service import public_digest_filter


def audit(session, day: date) -> dict:
    result = {"day": day.isoformat(), "visible": False}
    result["delivery"] = dict(
        session.execute(
            select(ReportDelivery.status, func.count())
            .where(ReportDelivery.period == "day", ReportDelivery.cutoff == day)
            .group_by(ReportDelivery.status)
        ).all()
    )
    report = session.scalar(
        select(DailyDigest).where(DailyDigest.report_date == day, public_digest_filter())
    )
    if report is None:
        return result

    meta = report.data_snapshot_json
    verdict = meta.get("review") or {}
    expected = [s.key for s in SECTIONS]
    sections = report.sections_json or []
    section_keys = [
        s.get("key")
        for s in sections
        if isinstance(s, dict)
        and s.get("status") == "success"
        and type(s.get("chars")) is int
        and s["chars"] > 0
    ]
    raw_checks = verdict.get("checks") or []
    checks = [v for v in raw_checks if isinstance(v, dict)]
    valid = [
        v.get("key")
        for v in checks
        if v.get("status") in ("pass", "unknown", "conflict")
        and all(isinstance(v.get(k), str) and v[k].strip() for k in ("quote", "finding", "reason"))
    ]
    models = verdict.get("models") or []
    # This verifies the stored trail, not the semantic accuracy of the model output.
    complete = (
        verdict.get("total") == len(valid) == len(raw_checks) == len(expected) + 1
        and valid == [*expected, "summary"]
        and isinstance(models, list)
        and len(models) == 2
        and models[0] != models[1]
        and all(isinstance(m, str) and m.strip() for m in models)
    )
    result.update(
        visible=True,
        status=report.status,
        metadata_linked=report.report_metadata_id is not None,
        content_chars=len((report.content_md or "").strip()),
        summary_chars=len((report.summary_md or "").strip()),
        complete_sections=len(section_keys),
        sections_in_order=section_keys == expected and len(sections) == len(expected),
        missing_packages=[k for k, v in (meta.get("package_rows") or {}).items() if not v],
        degraded_packages=meta.get("degraded") or [],
        review_status=verdict.get("status"),
        review_counts=dict(
            Counter(
                c.get("status") if c.get("status") in ("pass", "unknown", "conflict") else "invalid"
                for c in checks
            )
        ),
        review_trail_complete=complete,
        review_pass_confirmed=complete
        and verdict.get("status") == "passed"
        and all(c.get("status") == "pass" for c in checks),
        legacy_utc_news=bool(
            meta.get("edition") == "m3_daily"
            and not meta.get("news_sample")
            and (meta.get("package_rows") or {}).get("news")
        ),
    )
    return result


if __name__ == "__main__":
    target = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else datetime.now(SHANGHAI).date()
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout = '5s'"))
        print(json.dumps(audit(db, target), sort_keys=True))
