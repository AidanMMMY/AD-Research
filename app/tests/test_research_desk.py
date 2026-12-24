"""End-to-end ownership, disclosure and delivery isolation for the private desk."""

from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_user, get_db
from app.api.v1.research_desk import router
from app.core.database import Base
from app.models.cninfo_report import CninfoReport
from app.models.user import User
from app.services import research_desk as service


@pytest.fixture
def desk():
    app = FastAPI()
    app.include_router(router, prefix="/desk")
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db, TestClient(app) as client:
        db.add_all(
            [
                User(username=n, password_hash="x", role="admin" if n == "c" else "user")
                for n in "abc"
            ]
        )
        db.commit()
        app.dependency_overrides[get_db] = lambda: db

        def switch(uid):
            app.dependency_overrides[get_current_user] = lambda: db.get(User, uid)

        switch(1)
        yield db, client, switch
    engine.dispose()


def new(client):
    body = {
        "symbol": "000333.sz",
        "thesis": "private-thesis",
        "contrary": "private-risk",
        "due_on": service.today().isoformat(),
    }
    created = client.post("/desk/cases", json=body)
    assert created.status_code == 201
    view = client.get("/desk")
    assert "no-store" in view.headers["cache-control"]
    case = view.json()["cases"][0]
    assert created.json()["id"] == case["id"]
    assert case["due"] and not case["changed"]
    return case


def test_blind_reveal_and_revoke(desk):
    _, c, switch = desk
    new(c)
    url = "/desk/cases/1/exchanges"
    body = {"username": "b", "question": "what changed?"}
    assert c.post(url, json=body).is_success
    assert c.post(url, json=body).status_code == 409
    summary = c.get("/desk/brief")
    assert summary.json()["count"] == 1 and "private-" not in summary.text
    switch(2)
    assert c.get("/desk/brief").json() == {"count": 0, "invites": 1, "items": []}
    before = c.get("/desk")
    assert before.json()["cases"] == []
    assert "private-" not in before.text
    switch(3)
    assert c.get("/desk").json()["incoming"] == []
    assert c.post(url, json=body).status_code == 404
    assert c.post("/desk/exchanges/1/reply", json={"answer": "not invited"}).status_code == 404
    assert c.delete("/desk/exchanges/1").status_code == 404
    switch(2)
    assert c.post("/desk/exchanges/1/reply", json={"answer": "independent"}).is_success
    assert c.post("/desk/exchanges/1/reply", json={"answer": "rewrite"}).status_code == 404
    after = c.get("/desk")
    assert "private-thesis" in after.text and "private-risk" not in after.text
    switch(1)
    assert c.get("/desk").json()["cases"][0]["shared"][0]["answer"] == "independent"
    assert c.delete("/desk/exchanges/1").is_success
    switch(2)
    assert c.get("/desk").json()["incoming"] == []


def report(db, i, day, symbol="000333.SZ"):
    db.add(
        CninfoReport(
            id=i,
            ts_code=symbol,
            stock_code=symbol[:6],
            announcement_id=str(i),
            announcement_title=f"2025年年度报告（修订{i}）",
            adjunct_url="file.pdf",
            adjunct_type="annual",
            announcement_time=datetime.now(UTC) - timedelta(days=day),
            is_periodic=True,
        )
    )
    db.commit()


def test_reviews_are_private_immutable_and_ack_only_seen_evidence(desk):
    db, c, switch = desk
    report(db, 1, 4)
    new(c)
    report(db, 2, 6)
    report(db, 3, -3)
    report(db, 4, 3, "000001.SZ")
    assert not c.get("/desk").json()["cases"][0]["changed"]
    report(db, 5, 2)
    case = c.get("/desk").json()["cases"][0]
    assert case["changed"] and case["filing"]["id"] == 5
    url = "/desk/cases/1/reviews"
    body = {
        "version": 1,
        "verdict": "revise",
        "evidence": "new basis",
        "due_on": (service.today() + timedelta(days=2)).isoformat(),
    }
    switch(3)
    assert c.post(url, json=body).status_code == 404
    switch(1)
    assert c.post(url, json={**body, "report_id": 4}).status_code == 422
    assert c.post(url, json={**body, "report_id": 5}).is_success
    assert c.post(url, json=body).status_code == 409
    case = c.get("/desk").json()["cases"][0]
    assert not case["changed"] and not case["due"]
    assert (
        case["thesis"] == "private-thesis"
        and case["reviews"][0]["report_title"] == "2025年年度报告（修订5）"
    )
    assert c.post("/desk/cases/1/exchanges", json={"username": "b", "question": "q"}).is_success
    assert c.post(url, json={**body, "version": 2, "verdict": "close"}).is_success
    assert c.get("/desk").json()["cases"][0]["archived"]
    switch(2)
    assert c.get("/desk").json()["incoming"] == []


def test_opt_in_mail_does_not_include_research(desk, monkeypatch):
    db, c, _ = desk
    mail = Mock(return_value=True)
    monkeypatch.setattr(service, "send_email", mail)
    new(c)
    assert service.daily_mail(db) == 0
    assert c.put("/desk/mail", json={"enabled": True}).status_code == 422
    monkeypatch.setattr(service, "mail_configured", lambda: True)
    db.get(User, 1).email_verified_at = datetime.now(UTC)
    db.get(User, 1).email = "test@example.invalid"
    db.commit()
    assert c.put("/desk/mail", json={"enabled": True}).is_success
    assert service.daily_mail(db) == 1
    assert service.daily_mail(db) == 0
    assert (
        mail.call_count == 1
        and "private-" not in str(mail.call_args)
        and "000333" not in str(mail.call_args)
    )
    assert c.put("/desk/mail", json={"enabled": False}).is_success


def test_empty_inputs_and_spoofed_owners_are_rejected(desk):
    _, c, _ = desk
    body = {
        "symbol": "000333.SZ",
        "thesis": "reason",
        "contrary": "condition",
        "due_on": service.today().isoformat(),
    }
    for patch in (
        {"owner_id": 2},
        {"symbol": "000333"},
        {"thesis": "  "},
        {"due_on": "2000-01-01"},
    ):
        assert c.post("/desk/cases", json={**body, **patch}).status_code == 422


def test_opt_in_for_admin_created_user_is_separate_from_login(desk, monkeypatch):
    from app.services import desk_mail

    db, c, switch = desk
    new(c)
    monkeypatch.setattr(service, "mail_configured", lambda: True)
    monkeypatch.setattr(desk_mail, "allowance", lambda uid, address: True)
    monkeypatch.setattr(desk_mail.secrets, "randbelow", lambda _: 321123)
    mock = Mock(return_value=True)
    monkeypatch.setattr(desk_mail, "send_email", mock)
    monkeypatch.setattr(service, "send_email", mock)
    req = {"email": "test@example.invalid"}
    proof = {**req, "code": "321123"}
    assert c.post("/desk/mail/code", json=req).status_code == 200
    assert mock.call_count == 1
    switch(2)
    assert c.post("/desk/mail/verify", json=proof).status_code == 422
    switch(1)
    assert (
        c.post("/desk/mail/verify", json={**proof, "email": "other@example.invalid"}).status_code
        == 422
    )
    assert c.post("/desk/mail/verify", json=proof).is_success
    assert c.post("/desk/mail/verify", json=proof).status_code == 422
    assert db.get(User, 1).email is None and db.get(User, 1).email_verified_at is None
    data = c.get("/desk").json()
    assert data["email_available"] and data["email_hint"] == "t***@example.invalid"
    assert not data["email_enabled"] and service.daily_mail(db) == 0
    assert c.put("/desk/mail", json={"enabled": True}).is_success
    assert service.daily_mail(db) == 1 and mock.call_count == 2
    assert mock.call_args.args[0] == req["email"]
    assert c.delete("/desk/mail/address").is_success
    assert not c.get("/desk").json()["email_enabled"]
    assert not c.get("/desk").json()["email_available"]


def test_reminder_code_attempt_budget_and_cooldown(desk, monkeypatch):
    from app.services import desk_mail

    db, c, _ = desk
    monkeypatch.setattr(service, "mail_configured", lambda: True)
    monkeypatch.setattr(desk_mail.secrets, "randbelow", lambda _: 11)
    monkeypatch.setattr(desk_mail, "send_email", Mock(return_value=True))
    counts = {}

    def fake_increment(k, ttl):
        counts[k] = counts.get(k, 0) + 1
        return counts[k], ttl

    monkeypatch.setattr(desk_mail, "_incr_with_ttl", fake_increment)
    req = {"email": "test@example.invalid"}
    assert c.post("/desk/mail/code", json=req).is_success
    assert c.post("/desk/mail/code", json=req).status_code == 429
    for _ in range(5):
        assert c.post("/desk/mail/verify", json={**req, "code": "333333"}).status_code == 422
    assert c.post("/desk/mail/verify", json={**req, "code": "000011"}).status_code == 422


def test_target_original_and_later_evidence_are_private_and_verifiable(desk):
    db, c, switch = desk
    origin = "公司计划实现营业收入增长10%。"
    progress = "本期营业收入同比增长5%。"
    symbol = "000333.SZ"
    for i, day in enumerate([10, 10, 11, 5, 2, -2, 1, 0], start=1):
        report(db, i, day, "000001.SZ" if i == 5 else symbol)
        row = db.get(CninfoReport, i)
        if i in (1, 8):
            row.announcement_title = "2024年年度报告" if i == 1 else "2024年年度报告（更正）"
        row.extracted_text = origin + "公司预计于年末确认收入100万元。" if i == 1 else progress
        row.extraction_status = "pending" if i == 7 else "extracted"
    db.commit()
    url = "/desk/targets?symbol=" + symbol
    groups = c.get(url + "&report_id=1").json()["groups"]
    assert groups[0]["lines"] == [{"quote": origin, "suggestion": "营业收入"}]
    assert c.get(url + "&report_id=5").status_code == 422
    target = {"report_id": 1, "quote": origin, "keyword": "营业收入"}
    body = {
        "symbol": symbol,
        "thesis": "private",
        "contrary": "risk",
        "due_on": service.today().isoformat(),
        "target": target,
    }
    for change in [{"keyword": "利润"}, {"quote": progress}, {"report_id": 5}]:
        assert (
            c.post("/desk/cases", json={**body, "target": {**target, **change}}).status_code == 422
        )
    assert c.post("/desk/cases", json=body).status_code == 201
    case = c.get("/desk").json()["cases"][0]
    assert case["target"]["quote"] == origin and case["changed"]
    url = "/desk/cases/1/evidence"
    result = c.get(url)
    assert "no-store" in result.headers["cache-control"]
    newest, other = result.json()["groups"]
    assert newest["id"] == 7 and not newest["has_text"] and other["id"] == 4
    assert other["lines"][0]["quote"] == progress
    assert c.post(
        "/desk/cases/1/exchanges", json={"username": "b", "question": "thoughts?"}
    ).is_success
    for uid in [2, 3]:
        switch(uid)
        assert c.get(url).status_code == 404
        assert origin not in c.get("/desk").text
    switch(1)
    review = {
        "version": 1,
        "verdict": "revise",
        "due_on": (service.today() + timedelta(days=1)).isoformat(),
        "outcome": "partial",
        "evidence": "check again",
    }
    path = "/desk/cases/1/reviews"
    assert c.post(path, json=review).status_code == 422
    for i in [1, 2, 3, 5, 6, 7, 8]:
        assert (
            c.post(
                path, json={**review, "citation": {"report_id": i, "quote": progress}}
            ).status_code
            == 422
        )
    assert c.post(path, json={**review, "citation": {"report_id": 4, "quote": progress}}).is_success
    db.get(CninfoReport, 4).extracted_text = "更换正文"
    db.commit()
    case = c.get("/desk").json()["cases"][0]
    assert case["changed"]
    assert case["reviews"][0]["citation"]["quote"] == progress
    assert case["reviews"][0]["outcome"] == "partial"
    assert c.post(path, json={**review, "version": 2, "outcome": "unclear"}).is_success
    assert c.get("/desk").json()["cases"][0]["changed"]
    ack = {**review, "version": 3, "outcome": "unclear"}
    assert c.post(path, json={**ack, "acknowledge_id": 8}).status_code == 422
    assert c.post(path, json={**ack, "acknowledge_id": 7}).is_success
    case = c.get("/desk").json()["cases"][0]
    assert not case["changed"] and not case["reviews"][0]["citation"]
