"""Only disposable SQLite recipients and an in-process SMTP capture."""

import json
import smtplib
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app.api.v1 import product_updates as api
from app.services import product_updates as m

NOW = datetime(2027, 1, 1, 18, 15, tzinfo=m.SH)
ITEM = {
    "title": "Test <news>",
    "description": "Read & compare",
    "action": "Open",
    "to": "/intelligence",
}
EDITION = {"id": "2026-12-29.1", "date": "2026-12-29", "items": [ITEM]}


@pytest.fixture
def mailbox(db_session, tmp_path, monkeypatch):
    path = tmp_path / "release-editions.json"
    path.write_text(json.dumps([EDITION]))
    capture = []
    monkeypatch.setattr(m.mail, "_send_via_smtp", lambda _, msg, to: capture.append((msg, to)))
    settings = SimpleNamespace(smtp_user="test@example.invalid", smtp_from=None)

    def deliver(now=NOW):
        return m._deliver(db_session, settings, now, path)

    return deliver, capture, path


def user(db, name, email, **kw):
    row = m.User(username=name, email=email, password_hash="unused", **kw)
    db.add(row)
    db.commit()
    return row


def test_single_private_delivery_and_week_boundary(db_session, mailbox):
    db = db_session
    send, out, path = mailbox
    user(db, "a", "a@example.org")
    user(db, "again", "A@example.org")
    user(db, "b", "b@example.org")
    user(db, "off", "off@example.org", is_active=False)
    user(db, "invalid", "invalid")
    user(db, "none", None)
    user(db, "pending", "pending@example.org", opening_status="sent")
    opt = user(db, "opt", "opt@example.org")
    assert api.get_preferences(opt, db).enabled
    api.update_preferences(api.Preference(enabled=False), opt, db)
    assert not api.get_preferences(opt, db).enabled
    assert send(NOW - timedelta(minutes=1)) == {}
    assert send() == {"pu_accepted": 2}
    assert {to for _, to in out} == {"a@example.org", "b@example.org"}
    for msg, to in out:
        assert msg["To"] == to and not msg["Cc"] and not msg["Bcc"]
        assert [p.get_content_type() for p in msg.get_payload()] == ["text/plain", "text/html"]
        html = msg.get_payload(1).get_payload(decode=True).decode()
        assert "&lt;news&gt;" in html and m.PREFERENCES in html
    assert send() == {}
    assert send(NOW + timedelta(days=7)) == {}
    assert len(out) == 2


def test_wont_redirect_or_ignore_late_optout(db_session, mailbox):
    send, out, path = mailbox
    a = user(db_session, "a", "a@example.org")
    b = user(db_session, "b", "b@example.org")
    m._freeze(db_session, NOW.date(), path)
    a.email = "changed@example.org"
    db_session.commit()
    m.set_subscription(db_session, b.id, False)
    assert send() == {"pu_skipped": 2}
    assert not out


@pytest.mark.parametrize(
    "error,outcome",
    [
        (smtplib.SMTPDataError(450, b"later"), "pu_retry"),
        (smtplib.SMTPRecipientsRefused({"a@example.org": (550, b"no")}), "pu_failed"),
        (smtplib.SMTPServerDisconnected(), "pu_uncertain"),
    ],
)
def test_only_explicit_temp_refusal_retries(db_session, mailbox, monkeypatch, error, outcome):
    send, out, _ = mailbox
    user(db_session, "a", "a@example.org")

    def refuse(*args):
        out.append(True)
        raise error

    monkeypatch.setattr(m.mail, "_send_via_smtp", refuse)
    assert send() == {outcome: 1}
    assert send(NOW + timedelta(minutes=9)) == {}
    for n in [1, 2, 3]:
        send(NOW + timedelta(minutes=10 * n))
    assert len(out) == (3 if outcome == "pu_retry" else 1)


def test_safe_links_and_friday_cutoff():
    late = {**EDITION, "date": "2026-12-25"}
    assert m.issue_for([late], NOW.date(), [late["id"]])["items"] == []
    assert m.issue_for([late, EDITION], NOW.date())["total"] == 1
    with pytest.raises(ValueError):
        m.issue_for([{**EDITION, "items": [{**ITEM, "to": "//elsewhere"}]}], NOW.date())


@pytest.mark.parametrize(
    "origin,tls,enabled,eligible",
    [
        ("https://www.alloyresearch.net", True, "1", True),
        ("https://alloyresearch.net/", True, "1", True),
        ("https://alloyresearch.net.example.org", True, "1", False),
        ("http://alloyresearch.net", True, "1", False),
        ("https://www.alloyresearch.net", False, "1", False),
        ("https://www.alloyresearch.net", True, "0", False),
    ],
)
def test_dispatch_requires_approved_site_tls_and_switch(
    monkeypatch, origin, tls, enabled, eligible
):
    from contextlib import nullcontext

    settings = SimpleNamespace(
        smtp_user=True,
        smtp_host=True,
        smtp_password=True,
        smtp_port=587,
        smtp_use_tls=tls,
        frontend_base_url=origin,
    )
    captured = []
    monkeypatch.setenv("PRODUCT_UPDATES_ENABLED", enabled)
    monkeypatch.setattr(m, "get_settings", lambda: settings)
    monkeypatch.setattr(m, "SessionLocal", nullcontext)
    monkeypatch.setattr(m, "_deliver", lambda *args: captured.append(True))
    m.dispatch_weekly_updates()
    assert bool(captured) is eligible


def test_unverified_excluded_and_other_report_delivery_is_untouched(db_session, mailbox):
    send, out, _ = mailbox
    a = user(db_session, "new", "unconfirmed@example.org")
    db_session.add(m.EmailVerification(user_id=a.id, code_hash="unused", expires_at=NOW))
    legacy = m.ReportDelivery(
        period="day", cutoff=NOW.date(), address_hash="isolated", uid=a.id, status="pending"
    )
    db_session.add(legacy)
    db_session.commit()
    assert send() == {}
    assert not out and legacy.status == "pending"
