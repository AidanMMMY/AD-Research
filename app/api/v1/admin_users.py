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
from app.config import auth_settings
from app.core.audit import client_ip_from_headers, record_audit
from app.core.log_sanitize import sanitize
from app.models.email_verification import EmailVerification
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.schemas.auth import UserResponse
from app.schemas.user import (
    MailSampleRequest,
    OpeningResendRequest,
    PasswordResetRequest,
    UserAdminResponse,
    UserCreateRequest,
    UserUpdateRequest,
)
from app.services import mail_samples
from app.services.account_opening import send_notice
from app.services.mail_samples import SampleKind
from app.services.password_policy import generate_random_password
from app.services.registration_service import revoke_password_reset_proofs

logger = logging.getLogger(__name__)

router = APIRouter(route_class=AccountRoute)


def _hash_password(password: str) -> str:
    """Hash a plaintext password with bcrypt."""
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def _revoke_proofs(db: Session, user_id: int) -> None:
    db.query(EmailVerification).filter(
        EmailVerification.user_id == user_id,
        EmailVerification.consumed_at.is_(None),
    ).update({"consumed_at": datetime.now(UTC)}, synchronize_session=False)


def _identity_available(db: Session, username: str, email: str | None, uid: int | None = None):
    others = db.query(User.id).filter(User.id != uid)
    if others.filter(User.username == username).first():
        raise HTTPException(409, "用户名已被使用，请核对用户列表")
    if (
        email
        and others.filter(
            (func.lower(func.trim(User.email)) == email) | (func.lower(User.username) == email)
        ).first()
    ):
        raise HTTPException(409, "邮箱已被使用，请核对用户列表")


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
    reset = bool(user.reset_notice)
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
        action=(
            "POST /admin/users"
            if create
            else (
                "POST /admin/users/{id}/reset-password"
                if reset
                else "POST /admin/users/{id}/resend-opening"
            )
        ),
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="user",
        target_id=uid,
        ip=client_ip_from_headers(dict(request.headers)),
        status_code=201 if create else 200,
        payload={"version": version, "delivery": "sending" if sending else "pending"},
    )
    if sending:
        outcome = (
            send_notice(email, username, credential, reset=True)
            if reset
            else send_notice(email, username, credential)
        )
        # A delayed SMTP response cannot promote a superseded or disabled invite.
        changed = (
            db.query(User)
            .filter(
                User.id == uid,
                User.email == email,
                User.username == username,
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
            action="SMTP password reset" if reset else "SMTP account opening",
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
    """Create one account with a server-generated credential."""
    if data.username == auth_settings.DATA_API_USERNAME:
        raise HTTPException(409, "该用户名为数据服务保留")
    _identity_available(db, data.username, data.email)
    user = User(**data.model_dump())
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
        or (user.email_verified_at is not None and not user.reset_notice)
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
    """Edit a stable identity and invalidate mail proofs bound to superseded data."""
    user = db.query(User).filter(User.id == user_id).with_for_update().first()
    if not user:
        raise HTTPException(404, "User not found")
    if data.expected_updated_at and user.updated_at:

        def utc(value):
            return value if value.tzinfo else value.replace(tzinfo=UTC)

        if utc(data.expected_updated_at) != utc(user.updated_at):
            raise HTTPException(409, "用户资料已变更，请刷新后重试")

    update_data = data.model_dump(exclude_unset=True, exclude={"expected_updated_at"})
    rename = data.username is not None and data.username != user.username
    move = data.email is not None and data.email != user.email
    if rename and auth_settings.DATA_API_USERNAME in (user.username, data.username):
        raise HTTPException(409, "数据服务账号不能改名或复用")
    if rename or move:
        _identity_available(db, data.username or user.username, data.email or user.email, user.id)
        if user.opening_status == "sending":
            retry = UserAdminResponse.model_validate(user).resend_after
            if retry and retry > datetime.now(UTC):
                raise HTTPException(409, "邮件提交中，请稍后再修改用户资料")

    # P0-2: last-admin protection — block writes that would leave zero
    # active admins in the system.
    assert_would_keep_at_least_one_admin(
        db,
        target_user_id=user.id,
        new_role=update_data.get("role"),
        new_is_active=update_data.get("is_active"),
    )

    if "role" in update_data and update_data["role"] != user.role:
        _revoke_all_refresh_tokens(db, user.id)
    if move:
        user.email_verified_at = None
        _revoke_proofs(db, user.id)
    if ((rename or move) and user.opening_pending) or update_data.get("is_active") is False:
        if user.opening_pending:
            user.opening_status = "pending"
            user.opening_version += 1
            user.opening_attempted_at = user.opening_expires_at = None
        _revoke_all_refresh_tokens(db, user.id)
        revoke_password_reset_proofs(db, user.id)

    for key, value in update_data.items():
        if (value is not None or key == "nickname") and hasattr(user, key):
            setattr(user, key, value)

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "用户名或邮箱已被使用，请刷新后重试") from exc
    db.refresh(user)

    record_audit(
        db,
        action="PUT /admin/users/{user_id}",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="user",
        target_id=user.id,
        payload={"changed_fields": sorted(update_data)},
        ip=client_ip_from_headers(dict(request.headers)),
        status_code=200,
        detail=f"Updated user '{user.username}'",
    )
    return user


@router.post("/{user_id}/reset-password", response_model=UserAdminResponse)
def reset_password(
    user_id: int,
    data: PasswordResetRequest,
    request: Request,
    db: Session = Depends(get_db),
    actor: UserResponse = Depends(require_admin),
):
    """Issue a fresh, expiring credential only to the confirmed account address."""
    user = db.query(User).filter(User.id == user_id).with_for_update().first()
    if not user:
        raise HTTPException(404, "User not found")
    if (
        actor.id == user.id
        or not user.is_active
        or user.username == auth_settings.DATA_API_USERNAME
    ):
        raise HTTPException(409, "请为其他已启用的个人账号重置密码")
    if user.opening_pending:
        raise HTTPException(409, "请在原账号下重发通知邮件")
    if not user.email:
        raise HTTPException(409, "请先编辑用户并补全邮箱")
    if (
        data.email != user.email
        or data.username != user.username
        or data.version != (user.opening_version or 0)
    ):
        raise HTTPException(409, "请刷新后重新核对用户名及收件邮箱")
    try:
        UserCreateRequest.valid_address(user.email)
    except ValueError as exc:
        raise HTTPException(409, "请先修正用户邮箱") from exc
    assert_would_keep_at_least_one_admin(db, target_user_id=user.id, new_is_active=False)
    user.reset_notice = True
    credential = _new_opening(user)
    _revoke_proofs(db, user.id)
    _revoke_all_refresh_tokens(db, user.id)
    return _deliver(db, user, credential, actor, request, create=False)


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


@router.get("/mail/preview/{kind}")
def preview_sample(kind: SampleKind, _: UserResponse = Depends(require_admin)):
    return mail_samples.preview(kind)


@router.post("/mail/sample/{kind}")
def send_sample(
    kind: SampleKind,
    data: MailSampleRequest,
    request: Request,
    db: Session = Depends(get_db),
    actor: UserResponse = Depends(require_admin),
):
    target = db.get(User, data.user_id)
    if (
        not target
        or not target.is_active
        or not (target.id == actor.id or target.mail_tester)
        or not target.email
        or target.email != data.email
    ):
        raise HTTPException(409, "请核对本人或指定样信账号的绑定邮箱")
    try:
        UserCreateRequest.valid_address(target.email)
    except ValueError as exc:
        raise HTTPException(409, "请先修正用户邮箱") from exc
    uid, address = target.id, target.email
    db.rollback()
    accepted = mail_samples.deliver(kind, address, actor.id)
    record_audit(
        db,
        action="SMTP sample",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="user",
        target_id=uid,
        ip=client_ip_from_headers(dict(request.headers)),
        payload={"kind": kind, "accepted": accepted},
    )
    return {"accepted": accepted}
