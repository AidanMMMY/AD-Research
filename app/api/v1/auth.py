"""Authentication API routes — login, refresh, logout, device management.

Token model:
  - access_token:  short-lived JWT (15 min), includes jti for revocation
  - refresh_token: long-lived opaque token (30 days), stored in DB as SHA-256 hash

Blacklist:
  - On logout, the access token's jti is written to Redis with TTL = remaining lifetime
  - get_current_user checks the blacklist on every authenticated request

Self-registration (2026-10-25 design §3): /register, /verify-registration,
/resend-verification, /check-username, /verify-link plus an
unverified-email login gate. Gated by AUTH_REGISTRATION_ENABLED.

Password reset (2026-10-25): /forgot-password, /reset-password,
/reset-link — reuses the registration OTP state machine with
purpose='password_reset' rows. Gated by AUTH_PASSWORD_RESET_ENABLED.
"""

import hashlib
import logging
import secrets
import uuid
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import bcrypt
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from jose import jwt
from sqlalchemy import func, update
from sqlalchemy.orm import Session

from app.api.account_route import AccountRoute
from app.api.deps import ACCESS_AUDIENCE, get_current_user, get_current_user_allow_password_change
from app.config import auth_settings, get_settings
from app.core.audit import client_ip_from_headers
from app.core.database import SessionLocal
from app.core.log_sanitize import sanitize
from app.core.rate_limit import (
    arm_password_reset_cooldown,
    arm_resend_cooldown,
    check_forgot_password_rate_limit,
    check_login_rate_limit,
    check_register_rate_limit,
    check_reset_verify_rate_limit,
    check_verify_rate_limit,
    clear_login_attempts,
)
from app.core.redis_client import blacklist_token
from app.models.email_verification import PURPOSE_PASSWORD_RESET, PURPOSE_REGISTER
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.models.user_device import UserDevice
from app.schemas.auth import (
    ChangePasswordRequest,
    ChangePasswordResponse,
    CheckUsernameResponse,
    DeviceResponse,
    ForgotPasswordRequest,
    LoginRequest,
    LoginResponse,
    ProfileUpdate,
    RefreshRequest,
    RefreshResponse,
    RegisterDeviceRequest,
    RegisterRequest,
    ResendVerificationRequest,
    ResetPasswordRequest,
    UserResponse,
    VerifyRegistrationRequest,
)
from app.services import registration_service
from app.services.password_policy import validate_password
from app.services.registration_service import CodeExpiredError, CodeInvalidError
from app.services.session_policy import deadline, limits
from app.services.user_activity import record

logger = logging.getLogger(__name__)

router = APIRouter(route_class=AccountRoute)

# ── Constants ──

ACCESS_TOKEN_MINUTES = 15  # short-lived


# ── DB helper ──


def _get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ── Crypto helpers ──


def _hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def _verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def _hash_token(token: str) -> str:
    """SHA-256 for storing refresh tokens."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _generate_refresh_token() -> str:
    """Cryptographically random opaque token."""
    return secrets.token_urlsafe(64)


def _generate_jti() -> str:
    """Unique identifier for JWT revocation."""
    return uuid.uuid4().hex


def _client_ip(http_request: Request) -> str | None:
    """Resolve the caller IP the same way /login does (XFF first)."""
    return client_ip_from_headers(dict(http_request.headers)) or (
        http_request.client.host if http_request.client else None
    )


# ── Token creation / verification ──


def create_access_token(user: User, session_id: int) -> str:
    """Create a short-lived JWT with a unique jti for revocation."""
    now = datetime.now(UTC)
    expire = now + timedelta(minutes=ACCESS_TOKEN_MINUTES)
    payload = {
        "sub": str(user.id),
        "aud": ACCESS_AUDIENCE,
        "purpose": "access",
        "sid": session_id,
        "role": user.role,
        "jti": _generate_jti(),
        "iat": now,
        "exp": expire,
    }
    return jwt.encode(payload, auth_settings.SECRET_KEY, algorithm="HS256")


def _remaining_ttl(exp: int | float) -> int:
    """Seconds until a Unix timestamp. Minimum 1."""
    return max(1, int(exp - datetime.now(UTC).timestamp()))


def _issue_token_pair(db: Session, user: User) -> tuple[str, str]:
    """Create an access token and persist a new refresh token.

    The caller owns the transaction/commit so token issuance can be atomic
    with login bookkeeping or a password change.
    """
    raw_refresh = _generate_refresh_token()
    now = datetime.now(UTC)
    session = RefreshToken(
        user_id=user.id,
        token_hash=_hash_token(raw_refresh),
        created_at=now,
        last_interaction_at=now,
        expires_at=now + timedelta(hours=limits(user.role)[1]),
    )
    db.add(session)
    db.flush()
    access_token = create_access_token(user, session.id)
    return access_token, raw_refresh


# ── Endpoints ──


@router.post("/login", response_model=LoginResponse)
def login(request: LoginRequest, http_request: Request, db: Session = Depends(_get_db)):
    """Authenticate a user, return access + refresh tokens.

    P0-5 (2026-07-16): rate-limited via Redis. 5 attempts / IP / minute
    and 20 / username / hour. Exceeding either window returns 429 with
    a ``Retry-After`` header.
    """
    client_ip = _client_ip(http_request)
    identity = request.username.strip()
    # Email and login name consume the same per-account allowance. Exact legacy
    # names containing @ retain precedence over new email aliases.
    account = db.query(User).filter(User.username == identity)
    limiter_name = identity
    if "@" in identity:
        exact = db.query(User.id).filter(User.username == identity).first()
        if not exact:
            account = db.query(User).filter(func.lower(User.email) == identity.lower())
            matches = account.with_entities(User.username).limit(2).all()
            if len(matches) == 1:
                limiter_name = matches[0][0]
                account = account.filter(User.username == limiter_name)
            else:
                account = account.filter(False)
    allowed, retry_after = check_login_rate_limit(client_ip, limiter_name)
    if not allowed:
        logger.warning(
            "Login rate-limited: %s",
            sanitize(f"ip={client_ip}"),
        )
        raise HTTPException(
            status_code=429,
            detail="Too many login attempts. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    user = account.with_for_update().first()
    if not user or not _verify_password(request.password, user.password_hash):
        record(db, user.id if user else None, "login_failed")
        logger.warning(
            "Failed login attempt: %s",
            sanitize(f"ip={client_ip}"),
        )
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if not user.is_active:
        record(db, user.id, "login_blocked")
        raise HTTPException(status_code=401, detail="User is inactive")

    # Self-registration gate (2026-10-25): an account whose email has not
    # been verified yet cannot log in while registration is enabled. The
    # detail string is a frontend contract — it must stay distinct from
    # the must_change_password 403 ("请先修改密码后再访问") so clients can
    # route to the right page.
    if not user.opening_allowed:
        record(db, user.id, "login_blocked")
        raise HTTPException(403, "opening credential unavailable")
    if (
        auth_settings.REGISTRATION_ENABLED
        and user.email
        and user.email_verified_at is None
        and not user.opening_pending
    ):
        logger.warning(
            "Login blocked, email not verified: %s",
            sanitize(f"ip={client_ip}"),
        )
        record(db, user.id, "login_blocked")
        raise HTTPException(status_code=403, detail="email not verified")

    # Successful login — clear the per-user counter so the user doesn't
    # carry forward a near-limit count from earlier wrong-password tries.
    clear_login_attempts(user.username)

    # Generate tokens
    access_token, raw_refresh = _issue_token_pair(db, user)
    db.commit()
    record(db, user.id, "login")

    return LoginResponse(
        access_token=access_token,
        refresh_token=raw_refresh,
        user=UserResponse(
            id=user.id,
            username=user.username,
            nickname=user.nickname,
            role=user.role,
            must_change_password=user.must_change_password,
        ),
    )


# ── Self-service registration (2026-10-25 design §3.2) ──
#
# API contract (shared with the web frontend; do not change unilaterally):
#   POST /register            201 {"detail":"verification email sent"}
#                             username taken → 400 "username already taken";
#                             email registered → same 201 (anti-enumeration)
#   POST /verify-registration 200 LoginResponse-shape (auto login)
#                             wrong code → 400 {"detail":"invalid code",
#                             "remaining_attempts":n}; expired/voided → 410
#   POST /resend-verification 202 {"detail":"resent"}; cooldown → 429
#                             {"detail":"cooldown"}; unknown email → 202
#   GET  /check-username      200 {"available":bool,"suggestions":[...]|null}
#   GET  /verify-link         302 → {FRONTEND_BASE}/register/verify?verified=…
#
# ── Password reset (2026-10-25; same OTP machinery, purpose-separated) ──
#
#   POST /forgot-password     202 {"detail":"reset email sent"} for ANY
#                             well-formed email (anti-enumeration); cooldown
#                             → 429 {"detail":"cooldown"}; 5/IP/h + 3/email/h
#   POST /reset-password      200 LoginResponse-shape (auto login; proof =
#                             email+code OR token); wrong code → 400
#                             {"detail":"invalid code","remaining_attempts":n};
#                             expired code/link → 410; same-as-old or policy
#                             violation → 422
#   GET  /reset-link          302 → {FRONTEND_BASE}/reset-password?token=…
#                             &email=… ; failure → …?error=expired|invalid


@router.post("/register", status_code=201)
def register(body: RegisterRequest, http_request: Request, db: Session = Depends(_get_db)):
    """Create an unverified account and dispatch the verification email.

    The response is identical for new and already-registered emails
    (enumeration protection) — the latter instead gets a "you already
    have an account" notice. SMTP failures never fail the request: the
    frontend offers a resend flow.
    """
    if not auth_settings.REGISTRATION_ENABLED:
        logger.info(
            "registration_blocked: switch disabled %s",
            sanitize(f"ip={_client_ip(http_request)}"),
        )
        raise HTTPException(status_code=404, detail="registration disabled")

    email = registration_service.normalize_email(body.email)
    client_ip = _client_ip(http_request)
    allowed, retry_after = check_register_rate_limit(client_ip, email)
    if not allowed:
        logger.info("registration_blocked: rate limited %s", sanitize(f"ip={client_ip}"))
        raise HTTPException(
            status_code=429,
            detail="Too many requests",
            headers={"Retry-After": str(retry_after)},
        )

    if error := registration_service.validate_email_format(body.email):
        raise HTTPException(status_code=422, detail=error)
    if error := registration_service.validate_username(body.username):
        raise HTTPException(status_code=422, detail=error)
    if error := validate_password(body.password):
        raise HTTPException(status_code=422, detail=error)

    if registration_service.username_taken(db, body.username):
        logger.info(
            "registration_blocked: username taken %s",
            sanitize(f"username={body.username} ip={client_ip}"),
        )
        raise HTTPException(status_code=400, detail="username already taken")

    existing = registration_service.get_user_by_email(db, email)
    if existing is not None:
        # Anti-enumeration: same 201, but nudge the real owner to sign in.
        registration_service.send_already_registered_notice(existing.email)
        logger.info(
            "registration_blocked: email already registered %s",
            sanitize(f"user_id={existing.id}"),
        )
        return {"detail": "verification email sent"}

    user, code, magic_link = registration_service.create_registration(
        db, email=email, username=body.username, password=body.password
    )
    db.commit()
    # Arm the 60s cooldown the moment the email goes out — the frontend
    # countdown starts right after this response.
    arm_resend_cooldown(user.email)
    registration_service.send_verification_email(user.email, code, magic_link)
    return {"detail": "verification email sent"}


@router.post("/verify-registration", response_model=LoginResponse)
def verify_registration(
    body: VerifyRegistrationRequest, http_request: Request, db: Session = Depends(_get_db)
):
    """Check the 6-digit code and sign the user in (access + refresh pair)."""
    email = registration_service.normalize_email(body.email)
    allowed, retry_after = check_verify_rate_limit(email)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many requests",
            headers={"Retry-After": str(retry_after)},
        )

    user = registration_service.get_user_by_email(db, email, lock=True)
    if user is None or not user.is_active or user.opening_pending:
        return JSONResponse(
            status_code=400,
            content={"detail": "invalid code", "remaining_attempts": 0},
        )

    try:
        registration_service.consume_verification_code(db, user, body.code.strip())
    except CodeExpiredError:
        db.rollback()
        return JSONResponse(status_code=410, content={"detail": "code expired"})
    except CodeInvalidError as exc:
        # Commit so the attempts bump survives across requests.
        db.commit()
        return JSONResponse(
            status_code=400,
            content={"detail": "invalid code", "remaining_attempts": exc.remaining_attempts},
        )

    access_token, raw_refresh = _issue_token_pair(db, user)
    db.commit()
    record(db, user.id, "signup")
    logger.info(
        "registration_verified: %s", sanitize(f"user_id={user.id} username={user.username}")
    )
    return LoginResponse(
        access_token=access_token,
        refresh_token=raw_refresh,
        user=UserResponse(
            id=user.id,
            username=user.username,
            nickname=user.nickname,
            role=user.role,
            must_change_password=user.must_change_password,
        ),
    )


@router.post("/resend-verification", status_code=202)
def resend_verification(
    body: ResendVerificationRequest, http_request: Request, db: Session = Depends(_get_db)
):
    """Re-issue the verification code (voids the previous one)."""
    email = registration_service.normalize_email(body.email)
    allowed, retry_after = check_register_rate_limit(_client_ip(http_request), email)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many requests",
            headers={"Retry-After": str(retry_after)},
        )

    user = registration_service.get_user_by_email(db, email, lock=True)
    if user is None or user.email_verified_at is not None or user.opening_pending:
        # Unknown / already-verified email: 202 without sending anything
        # (enumeration protection mirrors /register).
        return {"detail": "resent"}

    allowed, retry_after = arm_resend_cooldown(user.email)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="cooldown",
            headers={"Retry-After": str(retry_after)},
        )

    code, magic_link = registration_service.issue_verification_code(db, user)
    db.commit()
    registration_service.send_verification_email(user.email, code, magic_link)
    logger.info("registration_verification_resent: %s", sanitize(f"user_id={user.id}"))
    return {"detail": "resent"}


@router.get("/check-username", response_model=CheckUsernameResponse)
def check_username(username: str, db: Session = Depends(_get_db)):
    """Availability check for the registration form (debounced client-side)."""
    username = (username or "").strip()
    if not registration_service.USERNAME_RE.match(username):
        return CheckUsernameResponse(available=False, suggestions=None)
    if registration_service.username_taken(db, username):
        return CheckUsernameResponse(
            available=False,
            suggestions=registration_service.suggest_usernames(db, username),
        )
    return CheckUsernameResponse(available=True, suggestions=None)


@router.get("/verify-link")
def verify_link(token: str, db: Session = Depends(_get_db)):
    """Magic-link endpoint: verify the email via JWT, then 302 to the app.

    Always redirects (never returns JSON) — the target page reads
    ``verified`` and ``reason`` from the query string. Failure modes are
    indistinguishable to the user except by reason code.
    """
    frontend = get_settings().frontend_base_url.rstrip("/")

    def _redirect(
        verified: str, reason: str | None = None, email: str | None = None
    ) -> RedirectResponse:
        params: dict[str, str] = {"verified": verified}
        if reason:
            params["reason"] = reason
        if email:
            params["email"] = email
        return RedirectResponse(f"{frontend}/register/verify?{urlencode(params)}", status_code=302)

    try:
        user = registration_service.resolve_magic_link(db, token, PURPOSE_REGISTER, consume=True)
    except jwt.ExpiredSignatureError:
        return _redirect("0", reason="expired")
    except (jwt.JWTError, ValueError, TypeError, KeyError):
        return _redirect("0", reason="invalid")

    if user.opening_pending:
        db.rollback()
        return _redirect("0", reason="invalid")
    if user.email_verified_at is None:
        registration_service.mark_email_verified(db, user)
        db.commit()
        logger.info(
            "registration_verified via magic link: %s",
            sanitize(f"user_id={user.id} username={user.username}"),
        )
    return _redirect("1", email=user.email)


# ── Self-service password reset (2026-10-25) ──


@router.post("/forgot-password", status_code=202)
def forgot_password(
    body: ForgotPasswordRequest, http_request: Request, db: Session = Depends(_get_db)
):
    """Dispatch a reset email; 202 for every well-formed address.

    Anti-enumeration: unknown emails answer exactly like known ones and
    trigger no send. The 60s cooldown is armed for the address itself
    regardless of account existence — a 429 that only fired for registered
    addresses would leak which emails have accounts.
    """
    if not auth_settings.PASSWORD_RESET_ENABLED:
        logger.info(
            "password_reset_blocked: switch disabled %s",
            sanitize(f"ip={_client_ip(http_request)}"),
        )
        raise HTTPException(status_code=404, detail="password reset disabled")

    email = registration_service.normalize_email(body.email)
    client_ip = _client_ip(http_request)
    allowed, retry_after = check_forgot_password_rate_limit(client_ip, email)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many requests",
            headers={"Retry-After": str(retry_after)},
        )

    if error := registration_service.validate_email_format(body.email):
        raise HTTPException(status_code=422, detail=error)

    allowed, retry_after = arm_password_reset_cooldown(email)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="cooldown",
            headers={"Retry-After": str(retry_after)},
        )

    user = registration_service.get_user_by_email(db, email, lock=True)
    if user is not None and user.is_active and not user.opening_pending:
        code, reset_link = registration_service.issue_verification_code(
            db, user, purpose=PURPOSE_PASSWORD_RESET
        )
        db.commit()
        registration_service.send_password_reset_email(user.email, code, reset_link)
        logger.info("password_reset_requested: %s", sanitize(f"user_id={user.id}"))
    # Unknown/inactive email: same 202, nothing sent, no user_id in logs.
    return {"detail": "reset email sent"}


@router.post("/reset-password", response_model=LoginResponse)
def reset_password(
    body: ResetPasswordRequest, http_request: Request, db: Session = Depends(_get_db)
):
    """Verify the email proof, set the new password and sign the user in.

    Proof is either {email, code} (typed OTP) or {token} (the email button
    JWT). On success every existing refresh token is revoked (admin-reset
    pattern — other devices are kicked) and a fresh pair is returned so the
    current browser lands signed-in, avoiding a retype of the new password.
    """
    if not auth_settings.PASSWORD_RESET_ENABLED:
        raise HTTPException(status_code=404, detail="password reset disabled")

    if body.token:
        # Token mode: the proof is a signed 15-min JWT, not a guessable
        # code — no brute-force budget needed.
        try:
            user = registration_service.resolve_magic_link(
                db, body.token, PURPOSE_PASSWORD_RESET, consume=True
            )
        except jwt.ExpiredSignatureError:
            raise HTTPException(status_code=410, detail="reset link expired")
        except (jwt.JWTError, ValueError, TypeError, KeyError):
            raise HTTPException(status_code=400, detail="invalid reset link")
    else:
        email = registration_service.normalize_email(body.email or "")
        allowed, retry_after = check_reset_verify_rate_limit(email)
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail="Too many requests",
                headers={"Retry-After": str(retry_after)},
            )
        user = registration_service.get_user_by_email(db, email, lock=True)
        if user is None or not user.is_active:
            # Unknown email is indistinguishable from a wrong code.
            return JSONResponse(
                status_code=400,
                content={"detail": "invalid code", "remaining_attempts": 0},
            )

    if user.opening_pending:
        db.rollback()
        raise HTTPException(400, "invalid code")

    # Policy first, so a weak password cannot burn one of the 5 code
    # attempts; the same-as-old check deliberately runs AFTER the proof —
    # in front of it, anyone could confirm password guesses without a
    # valid code.
    if error := validate_password(body.new_password):
        db.rollback()
        raise HTTPException(status_code=422, detail=error)

    if not body.token:
        try:
            registration_service.consume_verification_code(
                db, user, (body.code or "").strip(), purpose=PURPOSE_PASSWORD_RESET
            )
        except CodeExpiredError:
            db.rollback()
            return JSONResponse(status_code=410, content={"detail": "code expired"})
        except CodeInvalidError as exc:
            # Commit so the attempts bump survives across requests.
            db.commit()
            return JSONResponse(
                status_code=400,
                content={"detail": "invalid code", "remaining_attempts": exc.remaining_attempts},
            )

    if _verify_password(body.new_password, user.password_hash):
        # Roll back the (uncommitted) code consumption so the code stays
        # usable for an immediate retry with a different password.
        db.rollback()
        raise HTTPException(status_code=422, detail="新密码不能与旧密码相同")

    user.password_hash = _hash_password(body.new_password)
    # A completed reset proves mailbox ownership — unlock unverified
    # accounts too (this is the documented way out of "registered but the
    # verify email never arrived and now I forgot the password").
    if user.email_verified_at is None:
        registration_service.mark_email_verified(db, user)
    # Admin-reset pattern: revoke every live refresh token, then issue a
    # fresh pair below so this session continues signed-in while other
    # devices are logged out.
    (
        db.query(RefreshToken)
        .filter(RefreshToken.user_id == user.id, RefreshToken.revoked.is_(False))
        .update({"revoked": True})
    )
    access_token, raw_refresh = _issue_token_pair(db, user)
    db.commit()
    record(db, user.id, "password_reset")
    clear_login_attempts(user.username)
    logger.info(
        "password_reset_completed: %s", sanitize(f"user_id={user.id} username={user.username}")
    )
    return LoginResponse(
        access_token=access_token,
        refresh_token=raw_refresh,
        user=UserResponse(
            id=user.id,
            username=user.username,
            nickname=user.nickname,
            role=user.role,
            must_change_password=user.must_change_password,
        ),
    )


@router.get("/reset-link")
def reset_link(token: str, db: Session = Depends(_get_db)):
    """Email-button hop: validate the reset JWT, then 302 to the app.

    On success the still-valid token is forwarded to the page
    (/reset-password?token=…&email=…) — the page posts it back to
    /reset-password, where the corresponding proof is consumed. Failures
    redirect with an ``error`` reason, never JSON (mirrors /verify-link).
    """
    frontend = get_settings().frontend_base_url.rstrip("/")

    def _redirect(query: dict[str, str]) -> RedirectResponse:
        return RedirectResponse(f"{frontend}/reset-password?{urlencode(query)}", status_code=302)

    try:
        user = registration_service.resolve_magic_link(
            db, token, PURPOSE_PASSWORD_RESET, consume=False
        )
    except jwt.ExpiredSignatureError:
        return _redirect({"error": "expired"})
    except (jwt.JWTError, ValueError, TypeError, KeyError):
        return _redirect({"error": "invalid"})
    return _redirect({"token": token, "email": user.email})


@router.get("/me", response_model=UserResponse)
def me(current_user: UserResponse = Depends(get_current_user_allow_password_change)):
    """Return the current authenticated user."""
    return current_user


@router.get("/profile")
def read_profile(
    current_user: UserResponse = Depends(get_current_user),
    db: Session = Depends(_get_db),
):
    user = db.get(User, current_user.id)
    if not user:
        raise HTTPException(404, "User not found")
    return {"username": user.username, "nickname": user.nickname, "email": user.email}


@router.patch("/me", response_model=UserResponse)
def edit_profile(
    data: ProfileUpdate,
    current_user: UserResponse = Depends(get_current_user),
    db: Session = Depends(_get_db),
):
    user = db.query(User).filter_by(id=current_user.id).with_for_update().first()
    if not user or not user.is_active or user.must_change_password:
        raise HTTPException(403, "账号状态已变更")
    user.nickname = data.nickname
    db.commit()
    return UserResponse.model_validate(user, from_attributes=True)


@router.post("/change-password", response_model=ChangePasswordResponse)
def change_password(
    request: ChangePasswordRequest,
    http_request: Request,
    current_user: UserResponse = Depends(get_current_user_allow_password_change),
    db: Session = Depends(_get_db),
):
    """Change the current user's own password and rotate the session.

    Verifies the old password, enforces the shared password policy and
    clears ``must_change_password``. Every existing refresh token is
    revoked, then a fresh access/refresh pair is returned so the current
    session stays signed in while other devices must log in again.
    """
    client_ip = client_ip_from_headers(dict(http_request.headers)) or (
        http_request.client.host if http_request.client else None
    )
    allowed, retry_after = check_login_rate_limit(client_ip, current_user.username)
    if not allowed:
        logger.warning(
            "Password change rate-limited: %s",
            sanitize(f"username={current_user.username} ip={client_ip}"),
        )
        raise HTTPException(
            status_code=429,
            detail="修改密码尝试过于频繁，请稍后重试",
            headers={"Retry-After": str(retry_after)},
        )

    user = db.query(User).filter(User.id == current_user.id).with_for_update().first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if not user.is_active or not user.opening_allowed:
        raise HTTPException(403, "开户凭证已失效，请联系管理员重新发送开户信")
    if not _verify_password(request.old_password, user.password_hash):
        raise HTTPException(status_code=400, detail="旧密码不正确")

    error = validate_password(request.new_password)
    if error:
        raise HTTPException(status_code=422, detail=error)

    if request.new_password == request.old_password:
        raise HTTPException(status_code=422, detail="新密码不能与旧密码相同")

    user.password_hash = _hash_password(request.new_password)
    user.must_change_password = False
    if user.opening_pending:
        # The correct temporary credential proves receipt at the bound address.
        user.opening_status = "completed"
        user.opening_expires_at = None
        user.email_verified_at = datetime.now(UTC)
    registration_service.revoke_password_reset_proofs(db, user.id)

    # Revoke every existing refresh token, including this session's old
    # token. Issue a replacement pair below so the current browser does
    # not get logged out when its short-lived access token expires.
    (
        db.query(RefreshToken)
        .filter(RefreshToken.user_id == user.id, RefreshToken.revoked.is_(False))
        .update({"revoked": True})
    )
    access_token, raw_refresh = _issue_token_pair(db, user)
    db.commit()
    record(db, user.id, "password_changed")
    # A successful change proves control of the old password; do not leave
    # the user carrying earlier near-limit failures into their next login.
    clear_login_attempts(user.username)

    logger.info(
        "User changed own password: %s",
        sanitize(f"user_id={user.id} username={user.username}"),
    )
    return ChangePasswordResponse(
        detail="密码修改成功",
        access_token=access_token,
        refresh_token=raw_refresh,
    )


@router.post("/refresh", response_model=RefreshResponse)
def refresh(request: RefreshRequest, db: Session = Depends(_get_db)):
    """Exchange a refresh token for a new access token (token rotation)."""
    # Compare and rotate in one statement. Keep the row ID stable so
    # logout can revoke the session even during a concurrent refresh.
    now = datetime.now(UTC)
    raw_refresh = _generate_refresh_token()
    stored = db.execute(
        update(RefreshToken)
        .where(
            RefreshToken.token_hash == _hash_token(request.refresh_token),
            RefreshToken.revoked.is_(False),
            RefreshToken.expires_at > now,
        )
        .values(token_hash=_hash_token(raw_refresh))
        .returning(
            RefreshToken.id, RefreshToken.user_id, RefreshToken.device_id,
            RefreshToken.created_at, RefreshToken.last_interaction_at, RefreshToken.expires_at,
        )
        .execution_options(synchronize_session=False)
    ).first()
    if stored is None:
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")
    user = db.get(User, stored.user_id)
    if not user or not user.is_active or not user.opening_allowed:
        db.rollback()
        raise HTTPException(status_code=401, detail="User inactive or deleted")
    if deadline(stored, user.role) <= datetime.now(UTC):
        db.rollback()
        raise HTTPException(status_code=401, detail="Login expired")
    access_token = create_access_token(user, stored.id)

    # Update device last_active.
    # Scope the UPDATE by user_id as well as device_id so a tampered or
    # stolen refresh token cannot update another user's device row (defence
    # in depth — stored.device_id already belongs to this user in normal
    # flow, but the extra predicate prevents cross-user writes if the
    # device_id is ever leaked/reused).
    if stored.device_id:
        (
            db.query(UserDevice)
            .filter(
                UserDevice.id == stored.device_id,
                UserDevice.user_id == user.id,
            )
            .update({"last_active_at": datetime.now(UTC)})
        )
    db.commit()

    return RefreshResponse(access_token=access_token, refresh_token=raw_refresh)


@router.post("/logout")
def logout(
    request: Request,
    current_user: UserResponse = Depends(get_current_user_allow_password_change),
    db: Session = Depends(_get_db),
):
    """Revoke this session, including previously issued access tokens."""
    db.query(RefreshToken).filter(
        RefreshToken.id == request.state.session_id,
        RefreshToken.user_id == current_user.id,
    ).update({"revoked": True})
    db.commit()
    record(db, current_user.id, "logout")
    blacklist_token(request.state.access_jti, ttl=_remaining_ttl(request.state.access_exp))
    return {"detail": "Logged out"}


# ── Device management ──


@router.post("/devices", response_model=DeviceResponse, status_code=201)
def register_device(
    body: RegisterDeviceRequest,
    current_user: UserResponse = Depends(get_current_user),
    db: Session = Depends(_get_db),
):
    """Register a device for push notifications and multi-device tracking."""
    user = db.get(User, current_user.id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    device = UserDevice(
        user_id=user.id,
        device_name=body.device_name,
        platform=body.platform,
        push_token=body.push_token,
    )
    db.add(device)
    db.commit()
    db.refresh(device)
    return device


@router.get("/devices", response_model=list[DeviceResponse])
def list_devices(
    current_user: UserResponse = Depends(get_current_user),
    db: Session = Depends(_get_db),
):
    """List all registered devices for the current user."""
    user = db.get(User, current_user.id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    return (
        db.query(UserDevice)
        .filter(UserDevice.user_id == user.id)
        .order_by(UserDevice.last_active_at.desc())
        .all()
    )


@router.delete("/devices/{device_id}")
def remove_device(
    device_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: Session = Depends(_get_db),
):
    """Remove a device registration."""
    user = db.get(User, current_user.id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    device = (
        db.query(UserDevice)
        .filter(UserDevice.id == device_id, UserDevice.user_id == user.id)
        .first()
    )
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")

    db.delete(device)
    db.commit()
    return {"detail": "Device removed"}
