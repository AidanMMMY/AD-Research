"""Admin user management API routes."""

import logging
import math
from datetime import UTC, datetime, timedelta

import bcrypt
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.account_route import AccountRoute
from app.api.deps import assert_would_keep_at_least_one_admin, get_db, require_admin
from app.core.audit import client_ip_from_headers, record_audit
from app.core.log_sanitize import sanitize
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.schemas.auth import UserResponse
from app.schemas.user import (
    OpeningResendRequest,
    PasswordResetRequest,
    UserAdminResponse,
    UserCreateRequest,
    UserUpdateRequest,
)
from app.services.account_opening import send_notice
from app.services.password_policy import generate_random_password, validate_password
from app.services.registration_service import revoke_password_reset_proofs

logger = logging.getLogger(__name__)

router = APIRouter(route_class=AccountRoute)


def _hash_password(password: str) -> str:
    """Hash a plaintext password with bcrypt."""
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def _resolve_initial_password(raw: str | None) -> str:
    """Validate an explicit password or generate a random one.

    Returns the plaintext to be hashed and echoed once in the response.
    Raises 422 with a Chinese detail when the explicit password violates
    the shared policy (see app.services.password_policy).
    """
    if raw is None or raw == "":
        return generate_random_password()
    error = validate_password(raw)
    if error:
        raise HTTPException(status_code=422, detail=error)
    return raw


def _revoke_all_refresh_tokens(db: Session, user_id: int) -> None:
    """Revoke every active refresh token of a user (password changed)."""
    (
        db.query(RefreshToken)
        .filter(RefreshToken.user_id == user_id, RefreshToken.revoked.is_(False))
        .update({"revoked": True})
    )


@router.get("", response_model=list[UserAdminResponse])
def list_users(
    db: Session = Depends(get_db),
    _: UserResponse = Depends(require_admin),
):
    """List all users (admin only)."""
    users = db.query(User).order_by(User.created_at.desc()).all()
    return users


def _new_opening(user: User) -> str:
    """Invalidate the old invitation before any new message can be accepted."""
    credential = generate_random_password(20)
    user.password_hash = _hash_password(credential)
    user.must_change_password = True
    user.opening_version = (user.opening_version or 0) + 1
    user.opening_status = "sending" if user.is_active else "pending"
    user.opening_attempted_at = datetime.now(UTC) if user.is_active else None
    user.opening_expires_at = (
        user.opening_attempted_at + timedelta(hours=24) if user.is_active else None
    )
    return credential


def _deliver(
    db: Session, user: User, credential: str, actor: UserResponse, request: Request, *, create: bool
) -> UserAdminResponse:
    """Commit the unique account and delivery lease before external I/O."""
    try:
        db.flush()
        uid, version = user.id, user.opening_version
        email, username, sending = user.email, user.username, user.opening_status == "sending"
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "用户名或邮箱已被使用，请核对用户列表") from exc

    record_audit(
        db,
        action="POST /admin/users" if create else "POST /admin/users/{id}/resend-opening",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="user",
        target_id=uid,
        ip=client_ip_from_headers(dict(request.headers)),
        status_code=201 if create else 200,
        payload={"version": version, "delivery": "sending" if sending else "pending"},
    )
    if sending:
        outcome = send_notice(email, username, credential)
        # A delayed SMTP response cannot promote a superseded or disabled invite.
        changed = (
            db.query(User)
            .filter(
                User.id == uid,
                User.email == email,
                User.opening_version == version,
                User.opening_status == "sending",
                User.is_active.is_(True),
            )
            .update({"opening_status": outcome}, synchronize_session=False)
        )
        db.commit()
        if not changed:
            raise HTTPException(409, "账号状态已变更，请刷新用户列表")
        record_audit(
            db,
            action="SMTP account opening",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="user",
            target_id=uid,
            payload={"delivery": outcome, "version": version},
        )
    db.refresh(user)
    return UserAdminResponse.model_validate(user)


@router.post("", response_model=UserAdminResponse, status_code=201)
def create_user(
    data: UserCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    actor: UserResponse = Depends(require_admin),
):
    """Create once, with server-generated credentials and a bound, immutable recipient."""
    if db.query(User.id).filter(User.username == data.username).first():
        raise HTTPException(409, "用户名已被使用，请核对用户列表")
    if db.query(User.id).filter(func.lower(func.trim(User.email)) == data.email).first():
        raise HTTPException(409, "邮箱已被使用，请核对用户列表")
    user = User(username=data.username, email=data.email, role=data.role, is_active=data.is_active)
    credential = _new_opening(user)
    db.add(user)
    return _deliver(db, user, credential, actor, request, create=True)


@router.post("/{user_id}/resend-opening", response_model=UserAdminResponse)
def resend_opening(
    user_id: int,
    data: OpeningResendRequest,
    request: Request,
    db: Session = Depends(get_db),
    actor: UserResponse = Depends(require_admin),
):
    user = db.query(User).filter(User.id == user_id).populate_existing().with_for_update().first()
    if not user:
        raise HTTPException(404, "账号不存在")
    if (
        actor.id == user.id
        or not user.is_active
        or not user.opening_pending
        or not user.must_change_password
        or not user.email
        or user.email_verified_at is not None
    ):
        raise HTTPException(409, "仅能为已启用、尚未完成首次改密的受邀账号发送开户信")
    if user.opening_version != data.version:
        raise HTTPException(409, "开户信状态已更新，请刷新后核对")
    retry_at = UserAdminResponse.model_validate(user).resend_after
    if retry_at and (delay := (retry_at - datetime.now(UTC)).total_seconds()) > 0:
        raise HTTPException(
            429, "请稍后再发送开户信", headers={"Retry-After": str(math.ceil(delay))}
        )
    credential = _new_opening(user)
    revoke_password_reset_proofs(db, user.id)
    _revoke_all_refresh_tokens(db, user.id)
    return _deliver(db, user, credential, actor, request, create=False)


@router.put("/{user_id}", response_model=UserAdminResponse)
def update_user(
    user_id: int,
    data: UserUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    actor: UserResponse = Depends(require_admin),
):
    """Update user role and active status (admin only)."""
    user = db.query(User).filter(User.id == user_id).with_for_update().first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    update_data = data.model_dump(exclude_unset=True)

    # P0-2: last-admin protection — block writes that would leave zero
    # active admins in the system.
    assert_would_keep_at_least_one_admin(
        db,
        target_user_id=user.id,
        new_role=update_data.get("role"),
        new_is_active=update_data.get("is_active"),
    )

    if update_data.get("is_active") is False:
        if user.opening_pending:
            user.opening_status = "pending"
            user.opening_version += 1
            user.opening_attempted_at = user.opening_expires_at = None
        _revoke_all_refresh_tokens(db, user.id)
        revoke_password_reset_proofs(db, user.id)

    for key, value in update_data.items():
        if value is not None and hasattr(user, key):
            setattr(user, key, value)

    db.commit()
    db.refresh(user)

    record_audit(
        db,
        action="PUT /admin/users/{user_id}",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="user",
        target_id=user.id,
        payload=update_data,
        ip=client_ip_from_headers(dict(request.headers)),
        status_code=200,
        detail=f"Updated user '{user.username}'",
    )
    return user


@router.post("/{user_id}/reset-password", response_model=dict)
def reset_password(
    user_id: int,
    data: PasswordResetRequest,
    request: Request,
    db: Session = Depends(get_db),
    actor: UserResponse = Depends(require_admin),
):
    """Reset a user's password (admin only).

    ``new_password`` optional — omitted means a random password is
    generated. The target user is flagged ``must_change_password=True``
    and all of their refresh tokens are revoked. The plaintext is
    returned once in ``initial_password``.
    """
    user = db.query(User).filter(User.id == user_id).with_for_update().first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if user.opening_pending:
        raise HTTPException(409, "请通过开户信重发入口更新临时密码")
    initial_password = _resolve_initial_password(data.new_password)

    user.password_hash = _hash_password(initial_password)
    user.must_change_password = True
    revoke_password_reset_proofs(db, user.id)
    _revoke_all_refresh_tokens(db, user.id)
    db.commit()

    logger.info(
        "Admin %s reset password for user_id=%s (%s)",
        sanitize(actor.username),
        user_id,
        sanitize(user.username),
    )

    record_audit(
        db,
        action="POST /admin/users/{user_id}/reset-password",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="user",
        target_id=user.id,
        payload={"new_password": "***"},  # never log the actual password
        ip=client_ip_from_headers(dict(request.headers)),
        status_code=200,
        detail=f"Reset password for user '{user.username}'",
    )
    return {"message": "Password reset successfully", "initial_password": initial_password}


@router.delete("/{user_id}", status_code=204)
def delete_user(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    actor: UserResponse = Depends(require_admin),
):
    """Delete a user (admin only)."""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # P0-2: last-admin protection — refuse to delete the final admin.
    assert_would_keep_at_least_one_admin(
        db,
        target_user_id=user.id,
        new_role=None,
        new_is_active=False,  # delete ⇒ not active anymore
    )

    deleted_username = user.username
    db.delete(user)
    db.commit()

    logger.warning(
        "Admin %s deleted user: %s",
        sanitize(actor.username),
        sanitize(f"user_id={user_id} username={deleted_username}"),
    )

    record_audit(
        db,
        action="DELETE /admin/users/{user_id}",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="user",
        target_id=user_id,
        payload={"username": deleted_username},
        ip=client_ip_from_headers(dict(request.headers)),
        status_code=204,
        detail=f"Deleted user '{deleted_username}'",
    )
    return None
