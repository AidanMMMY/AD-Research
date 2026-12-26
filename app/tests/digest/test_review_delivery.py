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
            return {key: {"quote": "测试原文", "finding": "测试判断"} for key in data}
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
