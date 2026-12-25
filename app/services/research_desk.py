"""User-specific research queue. Public filings are selected without loading their PDFs."""

from collections import defaultdict
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.cninfo_report import CninfoReport as Filing
from app.models.research_desk import DeskPreference, ResearchCase, ResearchExchange, ResearchReview
from app.models.user import User
from app.services import management_evidence as evidence
from app.services.transactional_email import send_email

SH = ZoneInfo("Asia/Shanghai")


def today() -> date:
    return datetime.now(SH).date()


def local_day(value):
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(SH).date()


def reports(db: Session, symbol: str):
    return db.query(Filing).filter(
        Filing.ts_code == symbol,
        Filing.is_periodic.is_(True),
        Filing.announcement_time <= datetime.now(UTC),
    )


def latest_report(options, target=None):
    v = next((v for v in options if not target or evidence.follows(v, target)), None)
    return {"id": v.id, "title": v.title, "date": v.published, "kind": v.kind} if v else None


def queue(db: Session, user_id: int):
    cases = (
        db.query(ResearchCase)
        .filter_by(owner_id=user_id)
        .order_by(ResearchCase.archived, ResearchCase.due_on, ResearchCase.id.desc())
        .all()
    )
    grouped = evidence.by_symbol(db, {c.symbol for c in cases if not c.archived})
    now = today()
    results = []
    for c in cases:
        filing = latest_report(grouped.get(c.symbol, []), c.target) if not c.archived else None
        results.append(
            {
                "id": c.id,
                "symbol": c.symbol,
                "version": c.version,
                "thesis": c.thesis,
                "target": c.target,
                "contrary": c.contrary,
                "due_on": c.due_on,
                "archived": c.archived,
                "created_on": local_day(c.created_at),
                "due": not c.archived and c.due_on <= now,
                "filing": filing,
                "changed": bool(filing and filing["id"] != c.report_cursor),
            }
        )
    return sorted(
        results, key=lambda c: (c["archived"], not (c["due"] or c["changed"]), c["due_on"])
    )


def address_for(user, pref):
    if pref and pref.verified_address:
        return pref.verified_address
    if user and user.email_verified_at:
        return user.email
    return None


def mail_configured():
    settings = get_settings()
    return bool(settings.smtp_host and settings.smtp_user and settings.smtp_password)


def available(user, pref):
    return bool(address_for(user, pref) and mail_configured())


def desk(db: Session, user_id: int):
    cases = queue(db, user_id)
    reviews = defaultdict(list)
    shared = defaultdict(list)
    for r in (
        db.query(ResearchReview)
        .join(ResearchCase)
        .filter(ResearchCase.owner_id == user_id)
        .order_by(ResearchReview.id.desc())
    ):
        reviews[r.case_id].append(
            {
                "verdict": r.verdict,
                "evidence": r.evidence,
                "day": local_day(r.created_at),
                "original_due": r.original_due,
                "report_title": r.report_title,
                "citation": r.citation,
                "outcome": r.outcome,
            }
        )
    for x, name in (
        db.query(ResearchExchange, User.username)
        .join(ResearchCase, ResearchCase.id == ResearchExchange.case_id)
        .join(User, User.id == ResearchExchange.recipient_id)
        .filter(ResearchCase.owner_id == user_id)
    ):
        shared[x.case_id].append(
            {"id": x.id, "username": name, "answer": x.answer, "question": x.question}
        )
    for c in cases:
        c.update(reviews=reviews[c["id"]], shared=shared[c["id"]])
    incoming = []
    for x, c, name in (
        db.query(ResearchExchange, ResearchCase, User.username)
        .join(ResearchCase, ResearchCase.id == ResearchExchange.case_id)
        .join(User, User.id == ResearchCase.owner_id)
        .filter(
            ResearchExchange.recipient_id == user_id,
            ResearchCase.archived.is_(False),
            User.is_active.is_(True),
        )
        .order_by(ResearchExchange.id.desc())
    ):
        # Reveal only the agreed fields after the independent response has been saved.
        incoming.append(
            {
                "id": x.id,
                "sender": name,
                "question": x.question,
                "symbol": c.symbol,
                "answer": x.answer,
                "thesis": c.thesis if x.answer else None,
            }
        )
    pref = db.get(DeskPreference, user_id)
    latest = (
        db.query(func.max(Filing.announcement_time))
        .filter(Filing.announcement_time <= datetime.now(UTC))
        .scalar()
    )
    user = db.get(User, user_id)
    address = address_for(user, pref)
    return {
        "cases": cases,
        "incoming": incoming,
        "today": today(),
        "coverage": local_day(latest) if latest else None,
        "email_enabled": bool(pref and pref.email_enabled),
        "email_available": available(user, pref),
        "email_hint": address[:1] + "***@" + address.partition("@")[2] if address else None,
        "has_reminder_address": bool(pref and pref.verified_address),
        "smtp_configured": mail_configured(),
        "last_success": pref.last_success if pref else None,
    }


def daily_mail(db: Session):
    """Opt-in only. Claim once before SMTP; ambiguous failures must not duplicate sends."""
    day = today()
    sent = 0
    ids = db.query(DeskPreference.user_id).filter_by(email_enabled=True).all()
    for (uid,) in ids:
        pref = db.get(DeskPreference, uid)
        user = db.get(User, uid)
        if (
            not user
            or not user.is_active
            or user.must_change_password
            or not available(user, pref)
            or not pref
            or pref.last_attempt == day
        ):
            continue
        if not any(c["due"] or c["changed"] for c in queue(db, uid)):
            continue
        claimed = (
            db.query(DeskPreference)
            .filter(
                DeskPreference.user_id == uid,
                DeskPreference.email_enabled.is_(True),
                (DeskPreference.last_attempt.is_(None) | (DeskPreference.last_attempt < day)),
            )
            .update({"last_attempt": day}, synchronize_session=False)
        )
        address = address_for(user, pref)
        db.commit()
        if not claimed:
            continue
        if send_email(address, *render_desk_reminder()):
            db.query(DeskPreference).filter_by(user_id=uid).update({"last_success": day})
            db.commit()
            sent += 1
    return sent


def render_desk_reminder() -> tuple[str, str, str]:
    text = "有研究事项等待核对。请登录 AlloyResearch，打开「研究跟踪」查看。可在该页关闭提醒。"
    return "AlloyResearch · 研究提醒", f"<p>{text}</p>", text
