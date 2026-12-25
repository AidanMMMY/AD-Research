"""Authenticated activity signals and administrator-only aggregate and history views."""

from datetime import UTC, datetime, time, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db, require_admin
from app.config import auth_settings
from app.models.audit_log import AuditLog
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.models.user_activity import UserActivity
from app.services import user_activity as activity
from app.services.session_policy import deadline, limits, utc

router = APIRouter()


class Signal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event: Literal["view", "engaged"]
    area: str


@router.get("/activity/session")
def session_status(
    request: Request, actor=Depends(get_current_user), db: Session = Depends(get_db)
):
    session = db.get(RefreshToken, request.state.session_id)
    if not session or session.revoked or session.user_id != actor.id:
        raise HTTPException(401, "Session expired")
    idle, hours = limits(actor.role)
    return {
        "remaining": max(
            0, int((deadline(session, actor.role) - datetime.now(UTC)).total_seconds())
        ),
        "idle_minutes": idle,
        "max_hours": hours,
    }


@router.post("/activity", status_code=204)
def signal(
    payload: Signal,
    request: Request,
    actor=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if payload.area not in activity.AREAS or (
        actor.role != "admin" and payload.area in {"运维", "管理"}
    ):
        raise HTTPException(422, "Invalid area")
    session = (
        db.query(RefreshToken)
        .filter_by(id=request.state.session_id, user_id=actor.id, revoked=False)
        .with_for_update()
        .first()
    )
    now = datetime.now(UTC)
    if session is None or deadline(session, actor.role) <= now:
        raise HTTPException(401, "Session expired")
    if payload.event == "engaged":
        if session.last_interaction_at is None or utc(
            session.last_interaction_at
        ) < now - timedelta(seconds=30):
            session.last_interaction_at = now
    activity.sample(db, actor.id, payload.event, payload.area, now)
    db.commit()


@router.get("/admin/activity")
def overview(
    days: int = Query(30, ge=1, le=90),
    include_admin: bool = False,
    _=Depends(require_admin),
    db: Session = Depends(get_db),
):
    return activity.summary(db, datetime.now(UTC), days, include_admin)


AUDIT_NAMES = {
    "POST /admin/users": "创建账号",
    "POST /admin/users/{id}/reset-password": "管理员重置密码",
    "POST /admin/users/{id}/resend-opening": "重新发送临时凭据",
    "PUT /admin/users/{user_id}": "编辑账号",
    "DELETE /admin/users/{user_id}": "删除账号",
    "SMTP password reset": "重置密码邮件",
    "SMTP account opening": "开户邮件",
    "SMTP sample": "模板样信",
}


@router.get("/admin/activity/logs")
def history(
    days: int = Query(30, ge=1, le=90),
    include_admin: bool = False,
    user_id: int | None = Query(None, gt=0),
    kind: Literal["all", "auth", "actions", "views", "audit"] = "all",
    page: int = Query(1, ge=1, le=10000),
    _=Depends(require_admin),
    db: Session = Depends(get_db),
):
    now = datetime.now(UTC)
    since = datetime.combine(
        now.astimezone(activity.CN).date() - timedelta(days=days - 1), time.min, activity.CN
    ).astimezone(UTC)
    users = db.query(User.id, User.username).filter(
        User.username != auth_settings.DATA_API_USERNAME
    )
    if not include_admin and kind != "audit":
        users = users.filter(User.role != "admin")
    names = dict(users.all())
    size = 20
    if kind == "audit":
        # Keep the administrator and target separate. Never expose stored payload, IP or detail.
        q = db.query(AuditLog).filter(
            AuditLog.created_at.between(since, now),
            AuditLog.target_type == "user",
            AuditLog.action.in_(list(AUDIT_NAMES)),
        )
        if user_id is not None:
            q = q.filter(AuditLog.target_id == str(user_id))
        q = q.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
    else:
        q = db.query(UserActivity).filter(
            UserActivity.at.between(since, now),
            UserActivity.user_id.in_(list(names)) | UserActivity.user_id.is_(None),
        )
        if user_id is not None:
            q = q.filter(UserActivity.user_id == user_id)
        groups = {"auth": activity.AUTH, "actions": activity.ACTIONS, "views": ("view", "engaged")}
        if kind in groups:
            q = q.filter(UserActivity.event.in_(groups[kind]))
        q = q.order_by(UserActivity.at.desc(), UserActivity.id.desc())
    items = []
    for item in q.offset((page - 1) * size).limit(size).all():
        if kind == "audit":
            target = int(item.target_id) if (item.target_id or "").isdigit() else None
            status = ""
            if item.action.startswith("SMTP"):
                detail = item.payload_diff if isinstance(item.payload_diff, dict) else {}
                status = {"sent": "邮件已提交", "failed": "发送未确认"}.get(
                    detail.get("delivery"), ""
                )
                if type(detail.get("accepted")) is bool:
                    status = "邮件已提交" if detail["accepted"] else "发送未确认"
            items.append(
                {
                    "id": item.id,
                    "at": utc(item.created_at),
                    "username": names.get(item.actor_user_id, "历史账号"),
                    "event": AUDIT_NAMES[item.action],
                    "area": names.get(target, "已删除账号"),
                    "status": status,
                }
            )
        else:
            items.append(
                {
                    "id": item.id,
                    "at": utc(item.at),
                    "username": names.get(item.user_id, "未识别账号"),
                    "event": item.event,
                    "area": item.area,
                    "status": "",
                }
            )
    return {"total": q.count(), "items": items, "page_size": size}
