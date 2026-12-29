"""Tests for the password policy, admin create/reset and self change-password.

Covers the 2026-10-24 user-management enhancement:
  * shared policy: >=8 chars, at least one letter and one digit, <=64 chars
  * opening and reset credentials are delivered by email only and require a password change
  * POST /auth/change-password verifies the old password, clears the flag,
    revokes old refresh tokens and returns a usable replacement session
  * login / /auth/me expose the ``must_change_password`` flag

Uses the in-memory SQLite pattern from test_auth_login.py (dependency
overrides + patched Redis helpers) — no real Postgres/Redis needed.
"""

from unittest.mock import patch

import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import deps as deps_module
from app.api.v1 import auth as auth_module
from app.api.v1 import deployments as deployments_module
from app.core.database import Base
from app.main import app
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.schemas.auth import UserResponse
from app.services.password_policy import (
    MAX_LENGTH,
    generate_random_password,
    validate_password,
)

ADMIN_PASSWORD = "Adm1n-passw0rd!"
USER_PASSWORD = "Us3r-passw0rd!"


@pytest.fixture
def db_session():
    """In-memory SQLite session shared across threads via StaticPool."""
    engine = create_engine(
        "sqlite:///:memory:",
        echo=False,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session_ = sessionmaker(bind=engine)
    session = Session_()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.fixture
def seeded_users(db_session):
    """One admin + one regular user with known passwords."""
    admin = User(
        username="pw_admin",
        password_hash=auth_module._hash_password(ADMIN_PASSWORD),
        role="admin",
        is_active=True,
    )
    member = User(
        username="pw_member",
        password_hash=auth_module._hash_password(USER_PASSWORD),
        role="user",
        is_active=True,
    )
    db_session.add_all([admin, member])
    db_session.commit()
    db_session.refresh(admin)
    db_session.refresh(member)
    return {"admin": admin, "member": member}


def _override_db(db_session):
    def _dep():
        try:
            yield db_session
        finally:
            pass

    return _dep


def _admin_override(user: User):
    return lambda: UserResponse(id=user.id, username=user.username, role=user.role)


class _AdminClient:
    """Context manager: TestClient wired for admin API calls."""

    def __init__(self, db_session, admin: User):
        self._db = db_session
        self._admin = admin
        self._cm = None

    def __enter__(self) -> TestClient:
        app.dependency_overrides[deps_module.get_db] = _override_db(self._db)
        app.dependency_overrides[deps_module.require_admin] = _admin_override(self._admin)
        self._cm = TestClient(app)
        return self._cm.__enter__()

    def __exit__(self, *exc):
        try:
            return self._cm.__exit__(*exc)
        finally:
            app.dependency_overrides.clear()


# ── Policy unit tests ──


def test_policy_rejects_too_short():
    assert validate_password("abc1234") is not None  # 7 chars


def test_policy_rejects_letters_only():
    assert validate_password("abcdefghijkl") is not None


def test_policy_rejects_digits_only():
    assert validate_password("123456789012") is not None


def test_policy_rejects_over_long():
    assert validate_password("a1" * 40) is not None  # 80 chars > MAX_LENGTH


def test_policy_rejects_multibyte_password_over_bcrypt_limit():
    # 26 chars but 74 UTF-8 bytes: character length alone is not enough.
    assert validate_password("a1" + "界" * 24) is not None


def test_policy_requires_ascii_digit():
    assert validate_password("abcdefghijk²") is not None


def test_policy_surrogate_returns_validation_error():
    # Lone surrogates cannot be UTF-8 encoded and must not become a 500.
    error = validate_password("a1" + "x" * 9 + "\ud800")
    assert error is not None
    assert "密码" in error


def test_policy_accepts_valid():
    assert validate_password("abcd1234efgh") is None
    assert validate_password("a1" * 4) is None  # exactly 8
    assert validate_password("A9" * (MAX_LENGTH // 2)) is None  # exactly 64


def test_generate_random_password_satisfies_policy():
    for _ in range(50):
        pw = generate_random_password()
        assert len(pw) == 16
        assert validate_password(pw) is None
        # No characters that break copy-paste into shells/JSON.
        assert not any(ch in pw for ch in ("'", '"', "\\", " "))


# ── Admin create / reset ──


def test_create_user_requires_a_unique_normalized_mailbox_and_no_explicit_password(
    db_session, seeded_users
):
    data = {"username": "invited", "email": "  Reader+One@Example.ORG "}
    with (
        _AdminClient(db_session, seeded_users["admin"]) as client,
        patch("app.api.v1.admin_users.send_notice", return_value="sent") as send,
    ):
        for bad in (
            "",
            "abc",
            "a@b",
            ".a@example.org",
            "a@b..org",
            "x@example.org\n",
            "a@-bad.org",
        ):
            assert (
                client.post("/api/v1/admin/users", json={**data, "email": bad}).status_code == 422
            )
        assert client.post("/api/v1/admin/users", json={"username": "invited"}).status_code == 422
        stale = generate_random_password(20)
        rejected = client.post("/api/v1/admin/users", json={**data, "password": stale})
        assert rejected.status_code == 422 and stale not in rejected.text
        malformed = client.post("/api/v1/auth/login", json={"password": stale})
        assert malformed.status_code == 422 and stale not in malformed.text
        assert (
            client.post(
                "/api/v1/admin/users", json={**data, "notification_email": "other@example.org"}
            ).status_code
            == 422
        )
        send.assert_not_called()
        result = client.post("/api/v1/admin/users", json=data)
        assert result.status_code == 201
        body = result.json()
        assert body["email"] == "reader+one@example.org" and body["delivery"] == "sent"
        assert "initial_password" not in body and "password_hash" not in body
        assert body["must_change_password"] is True and body["opening_version"] == 1
        for duplicate in (
            data,
            {**data, "email": "different@example.com"},
            {**data, "username": "other", "email": "reader+one@example.org"},
        ):
            assert client.post("/api/v1/admin/users", json=duplicate).status_code == 409
        send.assert_called_once()
        to, username, initial = send.call_args.args
        assert to == body["email"] and username == body["username"]
        assert len(initial) == 20 and validate_password(initial) is None
        user = db_session.get(User, body["id"])
        assert user.email_verified_at is None and user.opening_allowed
        assert auth_module._verify_password(initial, user.password_hash)
        assert initial not in result.text and initial not in client.get("/api/v1/admin/users").text
        from app.models.audit_log import AuditLog

        assert all(initial not in str(a.__dict__) for a in db_session.query(AuditLog))
        assert initial not in str(user.__dict__)


def test_disable_and_resend_opening(db_session, seeded_users):
    with (
        _AdminClient(db_session, seeded_users["admin"]) as client,
        patch("app.api.v1.admin_users.send_notice", return_value="sent") as send,
    ):
        result = client.post(
            "/api/v1/admin/users",
            json={
                "username": "newadmin",
                "email": "demo@example.org",
                "role": "admin",
                "is_active": False,
            },
        )
        assert result.status_code == 201 and result.json()["delivery"] == "pending"
        target = "/api/v1/admin/users/" + str(result.json()["id"])
        resend = target + "/resend-opening"
        assert client.post(resend, json={"version": 1}).status_code == 409
        assert client.put(target, json={"is_active": True}).status_code == 200
        send.assert_not_called()
        assert (
            client.post(resend, json={"version": 1, "email": "bad@example.org"}).status_code == 422
        )
        assert client.post(resend, json={"version": 1}).json()["delivery"] == "sent"
        assert client.post(resend, json={"version": 1}).status_code == 409
        assert client.post(resend, json={"version": 2}).status_code == 429
        assert client.post(target + "/reset-password", json={}).status_code == 409
        assert (
            client.put(
                "/api/v1/admin/users/" + str(seeded_users["admin"].id), json={"is_active": False}
            ).status_code
            == 409
        )
        assert client.put(target, json={"is_active": False}).json()["delivery"] == "pending"
        assert not db_session.get(User, result.json()["id"]).opening_allowed
        assert (
            client.post(
                f"/api/v1/admin/users/{seeded_users['member'].id}/resend-opening",
                json={"version": 1},
            ).status_code
            == 409
        )
        send.assert_called_once()


def test_failed_opening_is_unusable_then_reissued_for_first_change(db_session, seeded_users):
    from datetime import UTC, datetime, timedelta

    from app.models.audit_log import AuditLog

    target = "/api/v1/admin/users"
    with (
        _AdminClient(db_session, seeded_users["admin"]) as client,
        patch("app.api.v1.admin_users.send_notice", side_effect=["failed", "sent", "sent"]) as send,
        patch("app.api.deps.SessionLocal", sessionmaker(bind=db_session.get_bind())),
        patch("app.api.deps.is_token_blacklisted", return_value=False),
        patch("app.api.v1.auth.check_login_rate_limit", return_value=(True, 1)),
        patch("app.api.v1.auth.clear_login_attempts"),
        patch.object(auth_module.auth_settings, "REGISTRATION_ENABLED", True),
    ):
        app.dependency_overrides[auth_module._get_db] = _override_db(db_session)
        data = {"username": "visitor", "email": "bound@example.org"}
        r = client.post(target, json=data)
        assert r.status_code == 201 and r.json()["delivery"] == "failed"
        uid = r.json()["id"]
        endpoint = f"{target}/{uid}/resend-opening"

        def login(value):
            return client.post(
                "/api/v1/auth/login", json={"username": data["username"], "password": value}
            )

        def allow_retry():
            member = db_session.get(User, uid)
            member.opening_attempted_at = datetime.now(UTC) - timedelta(minutes=10)
            db_session.commit()

        rejected = send.call_args.args[2]
        assert login(rejected).status_code == 403
        assert client.post(target, json=data).status_code == 409
        allow_retry()
        assert client.post(endpoint, json={"version": 1}).json()["delivery"] == "sent"
        first = send.call_args.args[2]
        assert rejected != first and login(rejected).status_code == 401
        assert login(first[:4] + " " + first[4:]).status_code == 401
        opened = login(" " + first + "\u00a0").json()
        assert opened["user"]["must_change_password"] is True
        headers = {"Authorization": "Bearer " + opened["access_token"]}
        assert client.get("/api/v1/auth/devices", headers=headers).status_code == 403
        member = db_session.get(User, uid)
        member.opening_expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db_session.commit()
        assert login(first).status_code == 403
        assert login(" " + first).status_code == 401
        assert client.get("/api/v1/auth/me", headers=headers).status_code == 401
        assert (
            client.post(
                "/api/v1/auth/refresh", json={"refresh_token": opened["refresh_token"]}
            ).status_code
            == 401
        )
        allow_retry()
        assert client.post(endpoint, json={"version": 2}).json()["delivery"] == "sent"
        second = send.call_args.args[2]
        assert second != first and login(first).status_code == 401
        assert client.get("/api/v1/auth/me", headers=headers).status_code == 401
        assert login(" " + first).status_code == 401
        access = login(second + " ").json()["access_token"]
        headers = {"Authorization": "Bearer " + access}
        incomplete = client.post(
            "/api/v1/auth/change-password", json={"old_password": second}, headers=headers
        )
        assert incomplete.status_code == 422 and second not in incomplete.text
        for invalid in ("abc1234", "abcdefgh", "12345678", second):
            result = client.post(
                "/api/v1/auth/change-password",
                json={"old_password": " " + second, "new_password": invalid},
                headers=headers,
            )
            assert result.status_code == 422
        chosen = generate_random_password()
        result = client.post(
            "/api/v1/auth/change-password",
            json={"old_password": second + "\u00a0", "new_password": chosen},
            headers=headers,
        )
        assert result.status_code == 200
        assert result.json()["reauthenticate"] is True
        assert client.get("/api/v1/auth/me", headers=headers).status_code == 401
        assert login(" " + chosen).status_code == 401
        new_login = login(chosen).json()
        assert not new_login["user"]["must_change_password"]
        headers = {"Authorization": "Bearer " + new_login["access_token"]}
        assert client.get("/api/v1/auth/devices", headers=headers).status_code == 200
        db_session.expire_all()
        assert db_session.get(User, uid).email_verified_at
        assert db_session.get(User, uid).opening_status == "completed"
        assert client.post(endpoint, json={"version": 3}).status_code == 409
        assert send.call_count == 3
        assert db_session.query(User).filter_by(email=data["email"]).count() == 1
        assert not any(
            s in str(a.__dict__)
            for a in db_session.query(AuditLog)
            for s in (first, second, rejected)
        )


def test_opening_routes_reject_members(db_session, seeded_users):
    token, _ = auth_module._issue_token_pair(db_session, seeded_users["member"])
    db_session.commit()
    with (
        patch("app.api.deps.SessionLocal", sessionmaker(bind=db_session.get_bind())),
        patch("app.api.deps.is_token_blacklisted", return_value=False),
        patch("app.api.v1.admin_users.send_notice") as send,
        TestClient(app) as client,
    ):
        for path, body in [
            ("", {"username": "new", "email": "test@example.org"}),
            ("/1/resend-opening", {"version": 1}),
        ]:
            r = client.post(
                "/api/v1/admin/users" + path,
                json=body,
                headers={"Authorization": "Bearer " + token},
            )
            assert r.status_code == 403
        send.assert_not_called()


def test_reset_password_auto_generates_and_flags(db_session, seeded_users):
    member = seeded_users["member"]
    member.email = "reader@example.org"
    # Give the member an active refresh token to prove revocation.
    db_session.add(
        RefreshToken(
            user_id=member.id,
            token_hash="deadbeef" * 8,
            expires_at=auth_module.datetime.now(auth_module.UTC) + auth_module.timedelta(days=1),
        )
    )
    db_session.commit()

    with (
        _AdminClient(db_session, seeded_users["admin"]) as client,
        patch("app.api.v1.admin_users.send_notice", return_value="sent") as send,
    ):
        path = f"/api/v1/admin/users/{member.id}/reset-password"
        body = {"email": member.email, "username": member.username, "version": 0}
        assert client.post(path, json={**body, "email": "wrong@example.org"}).status_code == 409
        assert (
            client.post(path, json={**body, "new_password": generate_random_password()}).status_code
            == 422
        )
        resp = client.post(path, json=body)
        assert client.post(path, json=body).status_code == 409
    assert resp.status_code == 200, resp.text
    assert send.call_count == 1 and send.call_args.kwargs["reset"]
    initial = send.call_args.args[2]
    assert initial and validate_password(initial) is None
    assert resp.json()["reset_notice"] and initial not in resp.text
    assert not {"password", "initial_password", "password_hash"} & resp.json().keys()
    db_session.refresh(member)
    assert member.must_change_password is True
    assert auth_module._verify_password(initial, member.password_hash)
    pasted = " " + initial + "\u00a0"
    assert auth_module._credential_input(member, pasted) == initial
    member.is_active = False
    assert auth_module._credential_input(member, pasted) == pasted
    member.is_active = True
    member.opening_status = None
    assert auth_module._credential_input(member, pasted) == pasted
    assert auth_module._verify_password(
        auth_module._credential_input(member, pasted), auth_module._hash_password(pasted)
    )
    remaining = (
        db_session.query(RefreshToken)
        .filter(RefreshToken.user_id == member.id, RefreshToken.revoked.is_(False))
        .count()
    )
    assert remaining == 0


def test_reset_password_explicit_weak_422(db_session, seeded_users):
    member = seeded_users["member"]
    with _AdminClient(db_session, seeded_users["admin"]) as client:
        resp = client.post(
            f"/api/v1/admin/users/{member.id}/reset-password",
            json={"new_password": "onlyletters"},
        )
    assert resp.status_code == 422


# ── Login / me flag ──


def test_login_response_carries_must_change_password(db_session, seeded_users):
    member = seeded_users["member"]
    member.must_change_password = True
    db_session.commit()

    app.dependency_overrides[auth_module._get_db] = _override_db(db_session)
    with (
        patch("app.api.v1.auth.check_login_rate_limit", return_value=(True, 1)),
        TestClient(app) as client,
    ):
        try:
            resp = client.post(
                "/api/v1/auth/login",
                json={"username": member.username, "password": USER_PASSWORD},
            )
        finally:
            app.dependency_overrides.clear()

    assert resp.status_code == 200, resp.text
    assert resp.json()["user"]["must_change_password"] is True


def test_me_response_carries_must_change_password(db_session, seeded_users):
    member = seeded_users["member"]
    member.must_change_password = True
    db_session.commit()
    token, _ = auth_module._issue_token_pair(db_session, member)
    db_session.commit()

    # Exercise the real JWT dependency; only its DB/Redis infrastructure
    # is replaced with the in-memory fixtures.
    with (
        patch("app.api.deps.SessionLocal", return_value=db_session),
        patch("app.api.deps.is_token_blacklisted", return_value=False),
        TestClient(app) as client,
    ):
        resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})

    assert resp.status_code == 200, resp.text
    assert resp.json()["must_change_password"] is True


def test_password_change_pending_auth_boundaries_and_new_access(db_session, seeded_users):
    """Pending users may only use the password-recovery endpoints. After
    changing the password, the new access token passes the real auth
    dependency on a normal protected endpoint."""
    member = seeded_users["member"]
    member.must_change_password = True
    db_session.commit()
    old_access, old_refresh = auth_module._issue_token_pair(db_session, member)
    other_access, other_refresh = auth_module._issue_token_pair(db_session, member)
    db_session.commit()
    old_headers = {"Authorization": f"Bearer {old_access}"}

    app.dependency_overrides[auth_module._get_db] = _override_db(db_session)
    try:
        with (
            patch(
                "app.api.deps.SessionLocal",
                sessionmaker(bind=db_session.get_bind()),
            ),
            patch("app.api.deps.is_token_blacklisted", return_value=False),
            patch("app.api.v1.auth.check_login_rate_limit", return_value=(True, 1)),
            patch("app.api.v1.auth.clear_login_attempts"),
            TestClient(app) as client,
        ):
            blocked = client.get("/api/v1/auth/devices", headers=old_headers)
            assert blocked.status_code == 403, blocked.text

            me = client.get("/api/v1/auth/me", headers=old_headers)
            assert me.status_code == 200, me.text
            assert me.json()["must_change_password"] is True

            changed = client.post(
                "/api/v1/auth/change-password",
                headers=old_headers,
                json={"old_password": USER_PASSWORD, "new_password": "Fr3sh123"},
            )
            assert changed.status_code == 200, changed.text
            assert set(changed.json()) == {"detail", "reauthenticate"}
            for access, refresh in [(old_access, old_refresh), (other_access, other_refresh)]:
                headers = {"Authorization": f"Bearer {access}"}
                assert client.get("/api/v1/auth/me", headers=headers).status_code == 401
                assert client.get("/api/v1/auth/devices", headers=headers).status_code == 401
                assert client.post(
                    "/api/v1/auth/refresh", json={"refresh_token": refresh}
                ).status_code == 401
            login = client.post(
                "/api/v1/auth/login", json={"username": member.username, "password": "Fr3sh123"}
            )
            assert login.status_code == 200
            new_access = login.json()["access_token"]
            # No get_current_user override: this exercises JWT decoding,
            # the DB lookup and the post-change flag through the real path.
            allowed = client.get(
                "/api/v1/auth/devices",
                headers={"Authorization": f"Bearer {new_access}"},
            )
            assert allowed.status_code == 200, allowed.text
            assert allowed.json() == []
    finally:
        app.dependency_overrides.clear()


def test_password_change_pending_admin_is_blocked(db_session, seeded_users):
    admin = seeded_users["admin"]
    admin.must_change_password = True
    db_session.commit()
    token, _ = auth_module._issue_token_pair(db_session, admin)
    db_session.commit()

    app.dependency_overrides[deps_module.get_db] = _override_db(db_session)
    try:
        with (
            patch(
                "app.api.deps.SessionLocal",
                sessionmaker(bind=db_session.get_bind()),
            ),
            patch("app.api.deps.is_token_blacklisted", return_value=False),
            TestClient(app) as client,
        ):
            resp = client.get(
                "/api/v1/admin/users",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert resp.status_code == 403, resp.text
    finally:
        app.dependency_overrides.clear()


async def test_deployment_sse_rejects_password_change_pending_admin(db_session, seeded_users):
    """The SSE query-token auth helper must apply the same pending-password
    boundary as the standard admin dependency."""
    admin = seeded_users["admin"]
    admin.must_change_password = True
    db_session.commit()
    token, _ = auth_module._issue_token_pair(db_session, admin)
    db_session.commit()
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/deployments/logs/stream",
            "headers": [],
            "query_string": f"token={token}".encode("ascii"),
        }
    )

    with (
        patch("app.api.deps.SessionLocal", sessionmaker(bind=db_session.get_bind())),
        patch("app.api.deps.is_token_blacklisted", return_value=False),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await deployments_module._require_admin_for_sse(request)

    assert exc_info.value.status_code == 403


# ── change-password flow ──


def _change_password_client(db_session, user: User):
    """Wire overrides so /auth/change-password acts as ``user``."""
    app.dependency_overrides[auth_module._get_db] = _override_db(db_session)
    app.dependency_overrides[deps_module.get_current_user_allow_password_change] = _admin_override(
        user
    )
    return TestClient(app)


def test_change_password_full_flow(db_session, seeded_users):
    member = seeded_users["member"]
    member.must_change_password = True
    db_session.commit()

    with _change_password_client(db_session, member) as client:
        try:
            resp = client.post(
                "/api/v1/auth/change-password",
                json={"old_password": USER_PASSWORD, "new_password": "N3w-password99"},
            )
        finally:
            app.dependency_overrides.clear()
    assert resp.status_code == 200, resp.text
    assert resp.json()["reauthenticate"] is True

    db_session.refresh(member)
    assert member.must_change_password is False
    assert auth_module._verify_password("N3w-password99", member.password_hash)
    assert not auth_module._verify_password(USER_PASSWORD, member.password_hash)


def test_change_password_rate_limit_returns_429_and_retry_after(db_session, seeded_users):
    member = seeded_users["member"]
    with _change_password_client(db_session, member) as client:
        try:
            with patch(
                "app.api.v1.auth.check_login_rate_limit", return_value=(False, 37)
            ) as limited:
                resp = client.post(
                    "/api/v1/auth/change-password",
                    headers={"X-Forwarded-For": "203.0.113.9, 10.0.0.1"},
                    json={"old_password": USER_PASSWORD, "new_password": "N3w-password99"},
                )
        finally:
            app.dependency_overrides.clear()

    assert resp.status_code == 429, resp.text
    assert resp.headers["Retry-After"] == "37"
    limited.assert_called_once_with("203.0.113.9", member.username)


def test_change_password_success_clears_rate_limit_counter(db_session, seeded_users):
    member = seeded_users["member"]
    with _change_password_client(db_session, member) as client:
        try:
            with (
                patch("app.api.v1.auth.check_login_rate_limit", return_value=(True, 1)) as limited,
                patch("app.api.v1.auth.clear_login_attempts") as cleared,
            ):
                resp = client.post(
                    "/api/v1/auth/change-password",
                    json={"old_password": USER_PASSWORD, "new_password": "N3w-password99"},
                )
        finally:
            app.dependency_overrides.clear()

    assert resp.status_code == 200, resp.text
    cleared.assert_called_once_with(member.username)
    assert limited.call_args.args[1] == member.username


def test_change_password_wrong_old_password_400(db_session, seeded_users):
    member = seeded_users["member"]
    with _change_password_client(db_session, member) as client:
        try:
            resp = client.post(
                "/api/v1/auth/change-password",
                json={"old_password": "wr0ng-password", "new_password": "N3w-password99"},
            )
        finally:
            app.dependency_overrides.clear()
    assert resp.status_code == 400
    assert "旧密码" in resp.json()["detail"]


def test_change_password_rejects_same_old_and_new_password(db_session, seeded_users):
    member = seeded_users["member"]
    old_hash = member.password_hash
    with _change_password_client(db_session, member) as client:
        try:
            with patch("app.api.v1.auth.check_login_rate_limit", return_value=(True, 1)):
                resp = client.post(
                    "/api/v1/auth/change-password",
                    json={"old_password": USER_PASSWORD, "new_password": USER_PASSWORD},
                )
        finally:
            app.dependency_overrides.clear()

    assert resp.status_code == 422, resp.text
    assert "不能与旧密码相同" in resp.json()["detail"]
    db_session.refresh(member)
    assert member.password_hash == old_hash


def test_change_password_weak_new_password_422(db_session, seeded_users):
    member = seeded_users["member"]
    with _change_password_client(db_session, member) as client:
        try:
            resp = client.post(
                "/api/v1/auth/change-password",
                json={"old_password": USER_PASSWORD, "new_password": "short1"},
            )
        finally:
            app.dependency_overrides.clear()
    assert resp.status_code == 422


def test_change_password_ends_current_session_and_revokes_old_refresh(db_session, seeded_users):
    member = seeded_users["member"]
    old_refresh = "old-session-refresh"
    db_session.add(
        RefreshToken(
            user_id=member.id,
            token_hash=auth_module._hash_token(old_refresh),
            expires_at=auth_module.datetime.now(auth_module.UTC) + auth_module.timedelta(days=1),
        )
    )
    db_session.commit()

    with _change_password_client(db_session, member) as client:
        try:
            resp = client.post(
                "/api/v1/auth/change-password",
                json={"old_password": USER_PASSWORD, "new_password": "An0ther-pass77"},
            )
            assert resp.status_code == 200, resp.text
            assert set(resp.json()) == {"detail", "reauthenticate"}
            assert not (
                db_session.query(RefreshToken)
                .filter(RefreshToken.user_id == member.id, RefreshToken.revoked.is_(False))
                .count()
            )
            old_session = client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
            assert old_session.status_code == 401
        finally:
            app.dependency_overrides.clear()


@pytest.mark.parametrize("outcome", [True, False])
def test_account_email_delivery(db_session, seeded_users, monkeypatch, outcome):
    from types import SimpleNamespace

    from app.services import account_opening as notice
    from app.services.transactional_email import _build_message

    monkeypatch.setattr(
        notice,
        "get_settings",
        lambda: SimpleNamespace(
            smtp_host="test",
            smtp_port=465,
            smtp_password="test",
            smtp_user="test",
            smtp_from="test",
            frontend_base_url="https://www.alloyresearch.net",
        ),
    )
    monkeypatch.setattr(
        "app.api.v1.admin_users.generate_random_password", lambda length: "Example1&notreal"
    )
    with (
        _AdminClient(db_session, seeded_users["admin"]) as client,
        patch.object(notice, "send_email", return_value=outcome) as send,
    ):
        data = {"username": "example", "notification_email": "reader@example.org"}
        for extra in (
            {"password": "DontUse1"},
            {"notification_email": "a\n@example.org"},
            {"notification_email": "a@bad-.org"},
        ):
            assert client.post("/api/v1/admin/users", json={**data, **extra}).status_code == 422
        response = client.post("/api/v1/admin/users", json=data)
        assert response.status_code == 201
        assert response.json()["delivery"] == ("sent" if outcome else "failed")
        assert response.json()["must_change_password"] and "initial_password" not in response.json()
        assert "Example1" not in response.text
        assert client.post("/api/v1/admin/users", json=data).status_code == 409
        send.assert_called_once()
        args = send.call_args.args
        assert "Example1&amp;notreal" in args[2] and "Example1&notreal" in args[3]
        assert "https://www.alloyresearch.net/login" in args[2]
        assert send.call_args.kwargs == {"retry_once": False}
        assert all("24 小时" in part for part in args[2:])
        assert (
            "<b>"
            not in notice.render_notice("<b>", "A1", "https://example.org")[0]
            .split("用户名</td>")[1]
            .split("</tr>")[0]
        )
        mail = _build_message(notice.get_settings(), *args)
        assert "image/png" in [part.get_content_type() for part in mail.walk()]
        signature = "From your friend, Aidan"
        assert signature not in str(mail["Subject"]) and mail["From"] == "test"
        bodies = {
            part.get_content_type(): part.get_payload(decode=True).decode("utf-8")
            for part in mail.walk()
            if part.get_content_maintype() == "text"
        }
        for kind in ("text/plain", "text/html"):
            body = bodies[kind]
            assert body.count(signature) == 1
            assert body.index("很高兴你也来了") < body.index(signature) < body.index("临时密码")


def test_opening_requires_official_link_and_verified_transport_and_does_not_retry(
    monkeypatch, caplog
):
    from types import SimpleNamespace

    from app.services import account_opening, transactional_email

    settings = SimpleNamespace(
        smtp_host="mail.example.org",
        smtp_port=587,
        smtp_password="fake",
        smtp_user="test@example.org",
        smtp_from="test@example.org",
        frontend_base_url="https://www.alloyresearch.net",
        smtp_use_tls=False,
    )
    monkeypatch.setattr(account_opening, "get_settings", lambda: settings)
    monkeypatch.setattr(transactional_email, "get_settings", lambda: settings)
    credential = generate_random_password(20)
    send_args = ("recipient@example.org", "guest", credential)
    with patch.object(
        transactional_email, "_send_via_smtp", side_effect=TimeoutError(credential)
    ) as smtp:
        assert account_opening.send_notice(*send_args) == "failed"
        settings.smtp_use_tls = True
        settings.frontend_base_url = "https://example.org"
        assert account_opening.send_notice(*send_args) == "failed"
        smtp.assert_not_called()
        settings.frontend_base_url = "https://www.alloyresearch.net"
        assert account_opening.send_notice(*send_args) == "failed"
        smtp.assert_called_once()
    assert credential not in caplog.text and "recipient@example.org" not in caplog.text


def test_interrupted_opening_can_recover_after_the_lease(db_session, seeded_users):
    from datetime import UTC, datetime, timedelta

    user = User(
        username="aborted",
        email="aborted@example.org",
        role="user",
        is_active=True,
        password_hash=auth_module._hash_password(generate_random_password()),
        must_change_password=True,
        opening_status="sending",
        opening_version=1,
        opening_attempted_at=datetime.now(UTC) - timedelta(minutes=3),
    )
    db_session.add(user)
    db_session.commit()
    with (
        _AdminClient(db_session, seeded_users["admin"]) as client,
        patch("app.api.v1.admin_users.send_notice", return_value="sent") as send,
    ):
        endpoint = f"/api/v1/admin/users/{user.id}/resend-opening"
        assert client.post(endpoint, json={"version": 1}).status_code == 429
        user.opening_attempted_at = datetime.now(UTC) - timedelta(minutes=6)
        db_session.commit()
        assert client.post(endpoint, json={"version": 1}).json()["delivery"] == "sent"
        assert client.post(endpoint, json={"version": 1}).status_code == 409
        assert send.call_count == 1


def test_admin_identity_change_email_proofs_and_login(db_session, seeded_users):
    from app.models.email_verification import PURPOSE_PASSWORD_RESET, EmailVerification
    from app.services.registration_service import issue_verification_code

    member = seeded_users["member"]
    member.email = "old@example.org"
    member.email_verified_at = auth_module.datetime.now(auth_module.UTC)
    issue_verification_code(db_session, member)
    issue_verification_code(db_session, member, purpose=PURPOSE_PASSWORD_RESET)
    db_session.commit()
    old_hash = member.password_hash
    with (
        _AdminClient(db_session, seeded_users["admin"]) as client,
        patch("app.api.v1.auth.check_login_rate_limit", return_value=(True, 1)) as limited,
        patch("app.api.v1.auth.clear_login_attempts"),
        patch.object(auth_module.auth_settings, "REGISTRATION_ENABLED", False),
    ):
        app.dependency_overrides[auth_module._get_db] = _override_db(db_session)
        path = f"/api/v1/admin/users/{member.id}"
        assert client.put(path, json={"nickname": "   "}).status_code == 200
        assert client.put(path, json={"username": "pw_admin"}).status_code == 409
        assert client.put(path, json={"email": "bad"}).status_code == 422
        assert client.put(path, json={"mail_tester": True}).status_code == 422
        initial = client.get("/api/v1/admin/users").json()[1]
        edited = client.put(
            path,
            json={
                "email": " New@Example.org ",
                "username": "reader",
                "nickname": "  星河  ",
                "expected_updated_at": initial["updated_at"],
            },
        )
        assert edited.status_code == 200
        assert edited.json()["nickname"] == "星河"
        assert member.email == "new@example.org" and not member.email_verified_at
        assert member.password_hash == old_hash
        assert not db_session.query(EmailVerification).filter_by(consumed_at=None).count()

        def login(name):
            return client.post(
                "/api/v1/auth/login", json={"username": name, "password": USER_PASSWORD}
            )

        for name in ("pw_member", "old@example.org", "星河"):
            assert login(name).status_code == 401
        for name in ("reader", " New@Example.ORG "):
            result = login(name)
            assert result.status_code == 200 and result.json()["user"]["nickname"] == "星河"
            assert limited.call_args.args[1] == "reader"
        app.dependency_overrides[deps_module.get_current_user] = _admin_override(member)
        assert client.get("/api/v1/auth/profile").json()["email"] == "new@example.org"
        assert (
            client.patch("/api/v1/auth/me", json={"role": "admin", "nickname": "test"}).status_code
            == 422
        )
        assert client.patch("/api/v1/auth/me", json={"nickname": None}).json()["nickname"] is None


def test_reset_mail_failure_change_recipient_and_resend(db_session, seeded_users):
    member = seeded_users["member"]
    path = f"/api/v1/admin/users/{member.id}"
    with (
        _AdminClient(db_session, seeded_users["admin"]) as client,
        patch("app.api.v1.admin_users.send_notice", side_effect=["failed", "sent"]) as send,
    ):
        assert client.post(path + "/reset-password", json={}).status_code == 409
        assert client.put(path, json={"email": "one@example.org"}).status_code == 200
        confirmed = {"email": member.email, "username": member.username, "version": 0}
        response = client.post(path + "/reset-password", json=confirmed)
        assert response.json()["delivery"] == "failed" and not member.opening_allowed
        assert client.put(path, json={"email": "two@example.org"}).json()["delivery"] == "pending"
        assert client.post(path + "/resend-opening", json={"version": 1}).status_code == 409
        result = client.post(path + "/resend-opening", json={"version": 2})
        assert result.json()["delivery"] == "sent" and result.json()["reset_notice"]
        assert send.call_count == 2 and send.call_args.kwargs["reset"]
        assert send.call_args.args[0] == "two@example.org"
        assert send.call_args.args[2] != send.call_args_list[0].args[2]
        assert send.call_args.args[2] not in result.text


def test_samples_fixed_recipients_and_no_live_credentials(db_session, seeded_users):
    member = seeded_users["member"]
    member.email = "friend@example.org"
    db_session.commit()
    path = "/api/v1/admin/users/mail"
    with (
        _AdminClient(db_session, seeded_users["admin"]) as client,
        patch("app.services.mail_samples.deliver", return_value=True) as send,
    ):
        for kind in (
            "opening",
            "reset",
            "verify",
            "recover",
            "registered",
            "desk_verify",
            "reminder",
            "digest",
        ):
            res = client.get(path + "/preview/" + kind)
            assert res.status_code == 200 and res.json()["html"] and res.json()["text"]
            assert member.email not in res.text and "token=" not in res.text
            if kind in ("opening", "reset"):
                assert "DEMO-ONLY" in res.json()["text"]
                assert "data:image/png;base64," in res.json()["html"]
        send.assert_not_called()
        body = {"user_id": member.id, "email": member.email}
        endpoint = path + "/sample/reset"
        assert client.post(endpoint, json=body).status_code == 409
        member.mail_tester = True
        db_session.commit()
        assert client.post(endpoint, json={**body, "email": "other@example.org"}).status_code == 409
        assert client.post(endpoint, json=body).json() == {"accepted": True}
        send.assert_called_once()
        assert not member.must_change_password
    with TestClient(app) as client:
        assert client.get(path + "/preview/reset").status_code in (401, 403)


def test_mail_sample_is_separate_and_rate_limited(monkeypatch):
    from types import SimpleNamespace

    from app.services import mail_samples

    config = SimpleNamespace(
        smtp_host="mail.invalid",
        smtp_port=465,
        smtp_user="no-reply@example.org",
        smtp_password="fixture",
        frontend_base_url="https://www.alloyresearch.net",
    )
    monkeypatch.setattr(mail_samples, "get_settings", lambda: config)
    with (
        patch.object(mail_samples, "send_email", return_value=True) as send,
        patch.object(mail_samples, "get_redis_client") as redis,
    ):
        redis.return_value.set.side_effect = [True, False]
        assert mail_samples.deliver("reset", "viewer@example.org", 1)
        (to, subject, html, plain), kwargs = send.call_args
        assert to == "viewer@example.org" and "样信" in subject and "密码已重置" in subject
        assert all("DEMO-ONLY" in body and "SampleReader" in body for body in (html, plain))
        assert kwargs == {"retry_once": False}
        with pytest.raises(HTTPException) as err:
            mail_samples.deliver("opening", "viewer@example.org", 1)
        assert err.value.status_code == 429 and send.call_count == 1


def test_mixed_case_login_and_unique_aliases(db_session, seeded_users, monkeypatch):
    admin, member = seeded_users["admin"], seeded_users["member"]
    member.email = "mail@example.org"
    member.must_change_password = True
    db_session.commit()
    monkeypatch.setattr(auth_module.auth_settings, "REGISTRATION_ENABLED", False)
    with (
        _AdminClient(db_session, admin) as client,
        patch("app.api.v1.admin_users.send_notice") as send,
        patch("app.api.v1.auth.check_login_rate_limit", return_value=(True, 1)) as limit,
        patch("app.api.v1.auth.clear_login_attempts") as clear,
    ):
        app.dependency_overrides[auth_module._get_db] = _override_db(db_session)

        def login(alias, password):
            return client.post("/api/v1/auth/login", json={"username": alias, "password": password})

        for row, alias, password in [
            (admin, "PW_ADMIN", ADMIN_PASSWORD),
            (member, "  Pw_MeMbEr  ", USER_PASSWORD),
            (member, "MAIL@EXAMPLE.ORG", USER_PASSWORD),
        ]:
            response = login(alias, password)
            assert response.status_code == 200
            data = response.json()["user"]
            assert (data["id"], data["username"], data["role"]) == (row.id, row.username, row.role)
            assert data["must_change_password"] == row.must_change_password
            assert limit.call_args.args[1] == clear.call_args.args[0] == row.username

        clear.reset_mock()
        wrong = login("PW_MEMBER", USER_PASSWORD.swapcase())
        assert limit.call_args.args[1] == member.username
        unknown = login("Missing", USER_PASSWORD)
        assert wrong.status_code == unknown.status_code == 401
        assert wrong.json() == unknown.json()
        clear.assert_not_called()
        limit.return_value = (False, 11)
        for alias in ["Pw_Member", "MAIL@example.org"]:
            blocked = login(alias, USER_PASSWORD)
            assert blocked.status_code == 429 and blocked.headers["retry-after"] == "11"
            assert limit.call_args.args[1] == member.username

        url = "/api/v1/admin/users"
        for value in ("PW_MEMBER", auth_module.auth_settings.DATA_API_USERNAME.upper()):
            assert client.post(url, json={"username": value, "email": "free@example.org"}).status_code == 409
        assert client.put(f"{url}/{member.id}", json={"username": "PW_ADMIN"}).status_code == 409
        assert client.put(f"{url}/{member.id}", json={"username": "PW_MEMBER"}).status_code == 200
        send.assert_not_called()
        limit.return_value = (True, 1)
        member.is_active = False
        db_session.commit()
        assert login("pw_member", USER_PASSWORD).status_code == 401


def test_legacy_username_email_ambiguity_denies_both_accounts(db_session, seeded_users):
    existing = seeded_users["member"]
    existing.email = "conflict@example.org"
    seeded_users["admin"].username = "Conflict@example.org"
    db_session.commit()
    with (
        _AdminClient(db_session, seeded_users["admin"]) as client,
        patch("app.api.v1.auth.check_login_rate_limit", return_value=(True, 1)),
        patch("app.api.v1.auth._issue_token_pair") as issue,
    ):
        app.dependency_overrides[auth_module._get_db] = _override_db(db_session)
        for value in (USER_PASSWORD, ADMIN_PASSWORD):
            response = client.post(
                "/api/v1/auth/login", json={"username": "Conflict@example.org", "password": value}
            )
            assert response.status_code == 401
            assert response.json() == {"detail": "Invalid credentials"}
        issue.assert_not_called()


@pytest.mark.parametrize("reset", [False, True])
def test_opening_selection_is_one_literal_line(reset):
    import re
    from html import unescape

    from app.services.account_opening import render_notice
    from app.services.password_policy import opening_password_input

    sample = "Demo+&=2[5]*" + "X" * 8
    html, plain = render_notice("demo", sample, "https://example.org/login", reset=reset)
    assert len(sample) == 20 and sample not in html
    assert unescape(re.search(r'<code class="key"[^>]*>(.*?)</code>', html)[1]) == sample
    assert plain.splitlines().count(sample) == 1
    assert opening_password_input(" " + sample + "\u00a0") == sample
    for raw in ("   " + sample, sample + "\t", " " + sample[:-1], "\u200b" + sample):
        assert opening_password_input(raw) == raw
