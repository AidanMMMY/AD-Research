import re
import smtplib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.models.digest import OpportunityEdition, ReportDelivery
from app.models.user import User
from app.services.digest import delivery, review
from app.services.digest.prompts import SECTIONS


def test_review_held_and_incomplete(monkeypatch):
    monkeypatch.setenv("REPORT_DUAL_REVIEW", "1")
    calls = []

    def check(kind, system, data, models):
        calls.append(kind)
        if kind == "report_evidence":
            return {key: {"source": int(re.search(r"\[(\d+)\]", data[key]).group(1)), "finding": "测试判断"} for key in data}
        return {key: {"status": "conflict", "reason": "口径不相同"} for key in data}

    monkeypatch.setattr(review, "_call", check)
    values = SimpleNamespace(
        content_md="\n\n".join("## " + s.title + "\n\n测试原文" for s in SECTIONS),
        summary_md="摘要",
    )
    ctx = SimpleNamespace(
        window_end=datetime.now(UTC), facts={k: "测试原文" for s in SECTIONS for k in s.facts_keys}
    )
    result = review.review_daily(ctx, values)
    assert result["status"] == "held" and len(result["checks"]) == 7
    assert calls == ["report_evidence", "report_review"] * 2
    assert review.verify([("a", "证据不匹配", "草稿")])["status"] == "pending"
    assert calls[-1] == "report_evidence"
    assert review.verify([])["status"] == "insufficient"
    monkeypatch.setattr(review, "_call", lambda *_: {})
    assert review.verify([("a", "原文", "草稿")])["status"] == "pending"


@pytest.mark.parametrize(
    "mode", ["accepted", "retry", "uncertain", "failed", "held", "archive", "changed"]
)
def test_outbox(db_session, monkeypatch, mode):
    db = db_session
    monkeypatch.setenv("REPORT_DUAL_REVIEW", "1")
    monkeypatch.setenv("REPORT_EMAIL_ENABLED", "1")
    day = datetime.now(delivery.SH).date()
    db.add(
        OpportunityEdition(
            period="week",
            cutoff=day,
            payload={
                "topics": [{"key": "never disclose this"}],
                "archive": mode == "archive",
                "review": {"status": "held" if mode == "held" else "passed"},
            },
        )
    )
    for i, value in enumerate(
        ["reader@example.org", "READER@example.org", None, "invalid", "other@example.org"]
    ):
        db.add(User(username=f"user{i}", email=value, password_hash="disabled", is_active=i != 4))
    db.commit()
    delivery.enqueue(db, "week", day - timedelta(days=1))
    delivery.enqueue(db, "week", day)
    db.commit()
    delivery.enqueue(db, "week", day)
    db.commit()
    row = db.query(ReportDelivery).one()
    if mode == "changed":
        db.get(User, row.uid).email = "changed@example.org"
        db.commit()
    settings = SimpleNamespace(smtp_user="notice@example.org", smtp_from=None)
    calls = []

    def send(_, msg, to):
        assert to == "reader@example.org" and not msg.get("Cc")
        body = msg.get_payload()[0].get_payload(decode=True).decode()
        assert "never disclose this" not in body and f"cutoff={day}" in body
        calls.append(1)
        if mode == "retry":
            raise smtplib.SMTPDataError(450, b"later")
        if mode == "failed":
            raise smtplib.SMTPRecipientsRefused({to: (550, b"refused")})
        if mode == "uncertain":
            raise TimeoutError

    monkeypatch.setattr(delivery.mail, "_send_via_smtp", send)
    delivery._drain(db, settings)
    delivery._drain(db, settings)
    db.refresh(row)
    if mode in ("archive", "changed", "held"):
        assert not calls and row.status == "skipped"
    else:
        assert len(calls) == 1 and row.status == mode


def test_ambiguous_model_verdict_is_not_accepted(monkeypatch):
    from contextlib import nullcontext

    monkeypatch.setenv("REPORT_DUAL_REVIEW", "1")
    monkeypatch.setattr(review.trial, "workflow", lambda _: nullcontext())
    monkeypatch.setattr(review.trial, "preflight_blocked", lambda: False)
    responses = [
        ("DeepSeek-Flash", '{"a":{"quote":"测试证据","finding":"测试判断"}}'),
        ("MiniMax-M3.1-Flash", '{"a":{"status":"conflict","status":"pass","reason":"不能覆盖"}}'),
    ]

    def provider():
        model, raw = responses.pop(0)
        return SimpleNamespace(
            is_available=True, returned_model=model, model=model, complete=lambda *a, **k: raw
        )

    monkeypatch.setattr(review, "MiniMaxProvider", provider)
    verdict = review.verify([("a", "测试证据", "草稿")])
    assert verdict["status"] == "pending" and verdict["checks"] == []
    assert verdict["stage"] == "review" and verdict["reason"] == "response"
    assert verdict["response_issue"] == "duplicate_key"
    assert not responses and "不能覆盖" not in str(verdict)


def test_review_rejects_duplicate_items_before_provider_call(monkeypatch):
    monkeypatch.setenv("REPORT_DUAL_REVIEW", "1")
    monkeypatch.setattr(review, "_call", lambda *_: pytest.fail("unexpected call"))
    result = review.verify([("x", "材料一", "摘要一"), ("x", "材料二", "摘要二")])
    assert result["status"] == "pending" and result["reason"] == "duplicate_item"
    assert result["stage"] == "prepare" and result["total"] == 2


def test_review_pending_reason_never_exposes_invalid_model_payload(monkeypatch):
    monkeypatch.setenv("REPORT_DUAL_REVIEW", "1")

    def call(kind, *_):
        if kind == "report_evidence":
            return {key: {"quote": "测试证据", "finding": "测试判断"} for key in ("a", "b")}
        return {
            "a": {"status": "conflict", "reason": "原币单位不一致"},
            "b": {"status": "invalid", "reason": "bad-provider-response"},
        }

    monkeypatch.setattr(review, "_call", call)
    result = review.verify([("a", "测试证据", "草稿"), ("b", "测试证据", "草稿")])
    assert result["reason"] == "verdict" and result["stage"] == "review"
    assert result["status"] == "pending" and result["completed"] == 1
    assert result["checks"][0]["status"] == "conflict"
    assert "bad-provider-response" not in str(result)


@pytest.mark.parametrize("mode", ["pass", "held", "missing", "repeat", "same_model", "private"])
def test_readonly_daily_audit(db_session, mode):
    from app.models.digest import DailyDigest
    from app.services.digest.context import PUBLIC_SCOPE
    from scripts.audit_daily_digest import audit

    day = datetime.now(delivery.SH).date()
    checks = [
        {
            "key": key,
            "quote": "private text",
            "finding": "first",
            "reason": "second",
            "status": "pass",
        }
        for key in [*(s.key for s in SECTIONS), "summary"]
    ]
    if mode == "held":
        checks[-1]["status"] = "conflict"
    if mode == "missing":
        checks[-1]["quote"] = " "
    if mode == "repeat":
        checks[-1]["key"] = checks[0]["key"]
    meta = {
        "scope": "legacy_private" if mode == "private" else PUBLIC_SCOPE,
        "edition": "m3_daily",
        "package_rows": {"news": 60, "sellside": 0},
        "review": {
            "input_sha256": "private text",
            "recovery": {"status":"validated","batch":2,"stage":"review","cause":"private text"},
            "models": ["alpha", "alpha" if mode == "same_model" else "beta"],
            "status": "held" if mode == "held" else "passed",
            "total": 7,
            "checks": checks,
        },
    }
    db_session.add(
        DailyDigest(
            report_date=day,
            status="partial",
            summary_md="private text",
            content_md="private text",
            sections_json=[{"key": s.key, "status": "success", "chars": 12} for s in SECTIONS],
            data_snapshot_json=meta,
        )
    )
    db_session.flush()
    result = audit(db_session, day)
    assert "private text" not in str(result)
    if mode == "private":
        assert result == {"visible": False, "day": day.isoformat(), "delivery": {}}
        return
    assert result["sections_in_order"] and result["legacy_utc_news"]
    assert result["missing_packages"] == ["sellside"]
    assert result["sellside_at_snapshot"] == 0
    assert result["retry"] == "validated" and result["retry_batch"] == 2
    assert result["retry_cause"] is None and not result["third_pass_confirmed"]
    assert result["review_trail_complete"] == (mode in ("pass", "held"))
    assert result["review_pass_confirmed"] == (mode == "pass")


def test_shared_feed_cannot_ground_an_unrelated_section(monkeypatch):
    monkeypatch.setenv("REPORT_DUAL_REVIEW", "1")
    shared = "news " + ("本期资讯" * 300)
    rows = [("a", shared, "正文"), ("b", shared, "正文"), ("c", "板块证据", "正文")]
    calls = []

    def extract(kind, system, data, models):
        calls.append(kind)
        assert data["核对项"]["c"] == "板块证据"
        return {key: {"quote": "本期资讯", "finding": "测试结果"} for key, *_ in rows}

    monkeypatch.setattr(review, "_call", extract)
    verdict = review.verify(rows, shared_news=shared)
    assert verdict["status"] == "pending" and verdict["reason"] == "quote"
    assert calls == ["report_evidence"]
