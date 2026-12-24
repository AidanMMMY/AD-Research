"""Research decisions are private by default, including for platform admins."""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from redis.exceptions import RedisError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.models.research_desk import DeskPreference, ResearchCase, ResearchExchange, ResearchReview
from app.models.user import User
from app.schemas.research_desk import (
    Invite,
    MailChoice,
    NewCase,
    ReminderAddress,
    ReminderProof,
    Reply,
    Review,
)
from app.services import desk_mail
from app.services import management_evidence as evidence
from app.services import research_desk as service
from app.services.registration_service import normalize_email, validate_email_format

router = APIRouter()


def owned(db: Session, uid: int, case_id: int):
    case = (
        db.query(ResearchCase)
        .filter_by(id=case_id, owner_id=uid, archived=False)
        .with_for_update()
        .first()
    )
    if not case:
        raise HTTPException(404, "跟踪事项不存在或已归档")
    return case


def commit(db: Session):
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "记录已变化，请刷新后重试") from exc
    return {"ok": True}


@router.get("")
def get_desk(response: Response, db: Session = Depends(get_db), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    return service.desk(db, user.id)


@router.get("/brief")
def get_brief(response: Response, db: Session = Depends(get_db), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    pending = [c for c in service.queue(db, user.id) if c["due"] or c["changed"]]
    invites = (
        db.query(ResearchExchange)
        .join(ResearchCase)
        .join(User, User.id == ResearchCase.owner_id)
        .filter(
            ResearchExchange.recipient_id == user.id,
            ResearchExchange.answer.is_(None),
            User.is_active.is_(True),
            ResearchCase.archived.is_(False),
        )
        .count()
    )
    return {
        "count": len(pending),
        "invites": invites,
        "items": [{key: c[key] for key in ("symbol", "id", "due", "changed")} for c in pending[:3]],
    }


@router.get("/targets")
def targets(
    response: Response,
    symbol: str = Query(pattern=r"^[0-9]{6}\.(SH|SZ|BJ)$"),
    report_id: int | None = Query(None, gt=0),
    keyword: str = Query("", max_length=40),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return evidence.collect(db, symbol, report_id=report_id, keyword=keyword)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/cases/{case_id}/evidence")
def case_evidence(
    case_id: int,
    response: Response,
    report_id: int | None = Query(None, gt=0),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    response.headers["Cache-Control"] = "private, no-store"
    case = db.query(ResearchCase).filter_by(id=case_id, owner_id=user.id, archived=False).first()
    if not case or not case.target:
        raise HTTPException(404, "跟踪目标不存在或已归档")
    try:
        return evidence.collect(db, case.symbol, report_id=report_id, target=case.target)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def verified_source(db, symbol, ref, target=None):
    try:
        return evidence.snapshot(db, symbol, ref, target)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/cases", status_code=201)
def create(body: NewCase, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if body.due_on < service.today():
        raise HTTPException(422, "首次核对日期不能早于今天")
    symbol = body.symbol.upper()
    if len(symbol) == 6 and symbol.isdigit():
        raise HTTPException(422, "六位代码请带交易所后缀，例如 000333.SZ")
    target = verified_source(db, symbol, body.target) if body.target else None
    latest = target or service.latest_report(evidence.versions(db, symbol))
    db.add(
        ResearchCase(
            owner_id=user.id,
            symbol=symbol,
            due_on=body.due_on,
            thesis=body.thesis,
            target=target,
            contrary=body.contrary,
            report_cursor=latest["id"] if latest else 0,
        )
    )
    return commit(db)


@router.post("/cases/{case_id}/reviews")
def review(
    case_id: int, body: Review, db: Session = Depends(get_db), user=Depends(get_current_user)
):
    case = owned(db, user.id, case_id)
    if body.version != case.version:
        raise HTTPException(409, "另一处已更新该判断，请刷新后核对")
    close = body.verdict == "close"
    if not close and (not body.due_on or body.due_on <= service.today()):
        raise HTTPException(422, "请选择今天之后的下一次核对日期")
    citation = None
    report_id = body.report_id
    if case.target:
        if not body.outcome or (body.outcome != "unclear" and not body.citation):
            raise HTTPException(422, "请选取后续原文，或注明证据不足")
        if report_id is not None:
            raise HTTPException(422, "目标复盘请通过原文引用报告")
        if body.citation:
            citation = verified_source(db, case.symbol, body.citation, case.target)
            report_id = citation["id"]
        if body.acknowledge_id:
            latest = service.latest_report(evidence.versions(db, case.symbol), case.target)
            if body.citation or not latest or latest["id"] != body.acknowledge_id:
                raise HTTPException(422, "请刷新后核对最新报告")
            case.report_cursor = latest["id"]
    elif body.citation or body.outcome or body.acknowledge_id:
        raise HTTPException(422, "该判断未关联经营目标")
    filing = service.reports(db, case.symbol).filter_by(id=report_id).first() if report_id else None
    if report_id and not filing:
        raise HTTPException(422, "请核对证据所属标的")
    db.add(
        ResearchReview(
            case_id=case.id,
            original_due=case.due_on,
            verdict=body.verdict,
            evidence=body.evidence,
            report_id=report_id,
            citation=citation,
            outcome=body.outcome,
            report_title=filing.announcement_title if filing else None,
        )
    )
    if filing:
        case.report_cursor = filing.id
    case.version += 1
    if close:
        case.archived = True
        db.query(ResearchExchange).filter_by(case_id=case.id).delete()
    else:
        case.due_on = body.due_on
    return commit(db)


@router.post("/cases/{case_id}/exchanges")
def invite(
    case_id: int, body: Invite, db: Session = Depends(get_db), user=Depends(get_current_user)
):
    case = owned(db, user.id, case_id)
    recipient = db.query(User).filter_by(username=body.username, is_active=True).first()
    if not recipient or recipient.id == user.id:
        raise HTTPException(422, "请核对好友的完整平台用户名")
    db.add(ResearchExchange(case_id=case.id, recipient_id=recipient.id, question=body.question))
    return commit(db)


@router.post("/exchanges/{exchange_id}/reply")
def reply(
    exchange_id: int, body: Reply, db: Session = Depends(get_db), user=Depends(get_current_user)
):
    updated = (
        db.query(ResearchExchange)
        .filter_by(id=exchange_id, recipient_id=user.id, answer=None)
        .update(
            {"answer": body.answer, "answered_at": datetime.now(UTC)}, synchronize_session=False
        )
    )
    if not updated:
        raise HTTPException(404, "邀请已撤回或已回答")
    return commit(db)


@router.delete("/exchanges/{exchange_id}")
def revoke(exchange_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    allowed = db.query(ResearchCase.id).filter_by(owner_id=user.id)
    removed = (
        db.query(ResearchExchange)
        .filter(
            ResearchExchange.id == exchange_id,
            (ResearchExchange.case_id.in_(allowed) | (ResearchExchange.recipient_id == user.id)),
        )
        .delete(synchronize_session=False)
    )
    if not removed:
        raise HTTPException(404, "讨论不存在")
    return commit(db)


@router.put("/mail")
def mail(body: MailChoice, db: Session = Depends(get_db), user=Depends(get_current_user)):
    pref = db.query(DeskPreference).filter_by(user_id=user.id).with_for_update().first()
    if body.enabled and not service.available(db.get(User, user.id), pref):
        raise HTTPException(422, "需要已验证的提醒邮箱和可用的邮件设置")
    pref = pref or DeskPreference(user_id=user.id)
    pref.email_enabled = body.enabled
    db.add(pref)
    return commit(db)


@router.post("/mail/code")
def request_code(
    body: ReminderAddress, db: Session = Depends(get_db), user=Depends(get_current_user)
):
    address = normalize_email(body.email)
    if validate_email_format(address):
        raise HTTPException(422, "请检查邮箱格式")
    if not service.mail_configured():
        raise HTTPException(503, "暂未配置邮件服务")
    try:
        allowed = desk_mail.allowance(user.id, address)
    except RedisError as exc:
        raise HTTPException(503, "验证码服务暂不可用") from exc
    if not allowed:
        raise HTTPException(429, "发送过于频繁，请稍后再试")
    if not desk_mail.issue(db, user.id, address):
        raise HTTPException(502, "验证码发送失败，请稍后重试")
    return {"ok": True}


@router.post("/mail/verify")
def verify_address(
    body: ReminderProof, db: Session = Depends(get_db), user=Depends(get_current_user)
):
    if not desk_mail.verify(db, user.id, normalize_email(body.email), body.code):
        raise HTTPException(422, "验证码无效或已过期")
    return {"ok": True}


@router.delete("/mail/address")
def forget_address(db: Session = Depends(get_db), user=Depends(get_current_user)):
    pref = db.query(DeskPreference).filter_by(user_id=user.id).with_for_update().first()
    if pref:
        pref.email_enabled = False
        pref.verified_address = None
        desk_mail.clear_proof(pref)
    return commit(db)
