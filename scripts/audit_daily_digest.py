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
from app.services.digest import kimi_review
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

    def label(value, choices):
        return value if isinstance(value, str) and value in choices.split() else None

    def number(value):
        return value if type(value) is int and 0 <= value <= len(expected) + 1 else None

    correction = meta.get("correction") or {}
    first = correction.get("original_review") or verdict
    retry = (
        first.get("recovery")
        or verdict.get("recovery")
        or (correction.get("candidate_review") or {}).get("recovery")
        or {}
    )
    usage = correction.get("usage") or {}
    third = verdict.get("third") or {}
    result.update(
        visible=True,
        sentiment_at_snapshot=(meta.get("package_rows") or {}).get("sentiment"),
        third_counts=dict(Counter(
            v["status"] for v in third.get("checks") or []
            if isinstance(v, dict) and label(v.get("status"), "pass unknown conflict")
        )),
        rank_conflicts=len(verdict.get("rank_conflicts") or []),
        edit_method=label(correction.get("method"), "sentence_omission"),
        edit_failure=label(correction.get("failure"), "output_length invalid_json paused unavailable"),
        edit_rejection=label(
            (correction.get("rejection") or {}).get("reason"),
            "incomplete_edits bad_patch type unchanged expansion format numbers section_length length "
            "out_of_scope packet_too_large input_unavailable lease_or_input_changed",
        ),
        edit_finish=label(usage.get("finish"), "stop length content_filter other"),
        edit_tokens={
            k: usage[k] for k in ("input", "output", "reasoning_output", "non_reasoning_output")
            if type(usage.get(k)) is int and usage[k] >= 0
        },
        sellside_at_snapshot=(meta.get("package_rows") or {}).get("sellside"),
        delivery_gate=label(meta.get("delivery_gate"), "eligible blocked disabled"),
        valid_checks=len(valid),
        expected_checks=len(expected) + 1,
        failed_batch=number(verdict.get("failed_batch")),
        stage=label(verdict.get("stage"), "prepare evidence review"),
        interruption=label(
            verdict.get("reason"),
            "sections duplicate_item oversize output_truncated response missing_items quote finding verdict deferred",
        ),
        format_issue=label(verdict.get("response_issue"), "duplicate_key invalid_json"),
        indexed=verdict.get("evidence_format") == "source_span_v1",
        retry=label(retry.get("status"), "deferred attempted validated"),
        retry_batch=number(retry.get("batch")),
        retry_stage=label(retry.get("stage"), "evidence review"),
        retry_cause=label(retry.get("cause"), "gateway invalid_json"),
        correction=label(
            correction.get("status"), "adopted held pending unavailable already_attempted rejected"
        ),
        third=label(third.get("status"), "passed pending held"),
        third_pass_confirmed=bool(third and complete and kimi_review.approved(verdict)),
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
        and ("third" not in verdict or kimi_review.approved(verdict))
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
