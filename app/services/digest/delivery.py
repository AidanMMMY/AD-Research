"""One link-only, authenticated report notice per edition and normalized address."""

import logging
import os
import smtplib
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from html import escape
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_, select, update

from app.config import get_settings
from app.core.database import SessionLocal
from app.models.digest import DailyDigest, ReportDelivery
from app.models.user import User
from app.schemas.user import UserCreateRequest
from app.services import transactional_email as mail
from app.services.digest.context import PUBLIC_SCOPE

SH = ZoneInfo("Asia/Shanghai")
LABELS = {
    "day": "每日研报",
    "week": "机会雷达周报",
    "month": "机会雷达月报",
    "quarter": "机会雷达季报",
}
logger = logging.getLogger(__name__)


def enabled():
    return os.getenv("REPORT_EMAIL_ENABLED") == "1" and os.getenv("REPORT_DUAL_REVIEW") == "1"


def _address(value):
    try:
        address = UserCreateRequest.valid_address(value or "")
    except ValueError:
        return None, None
    return address, sha256(address.casefold().encode()).hexdigest()


def enqueue(db, period, cutoff):
    if not enabled() or cutoff != datetime.now(SH).date():
        return
    seen = set(
        db.scalars(
            select(ReportDelivery.address_hash).where(
                ReportDelivery.period == period, ReportDelivery.cutoff == cutoff
            )
        )
    )
    for uid, value in db.execute(
        select(User.id, User.email)
        .where(User.is_active.is_(True), User.email.is_not(None))
        .order_by(User.id)
    ):
        address, key = _address(value)
        if address and key not in seen:
            seen.add(key)
            db.add(ReportDelivery(period=period, cutoff=cutoff, address_hash=key, uid=uid))


def _approved(db, row):
    if row.cutoff != datetime.now(SH).date():
        return False
    if row.period == "day":
        digest = db.scalar(select(DailyDigest).where(DailyDigest.report_date == row.cutoff))
        if (
            not digest
            or digest.status not in ("success", "partial")
            or not digest.content_md
            or not digest.summary_md
        ):
            return False
        meta = digest.data_snapshot_json or {}
        if meta.get("scope") != PUBLIC_SCOPE or meta.get("edition") != "m3_daily" or meta.get("coverage_gaps"):
            return False
    else:
        from app.services.digest.revisions import current_edition

        edition = current_edition(db,row.period,row.cutoff)
        if not edition:
            return False
        meta = edition.payload
        if meta.get("archive") or meta.get("truncated") or not meta.get("topics"):
            return False
    review = meta.get("review", {})
    from app.services.digest.kimi_review import approved

    return approved(review)


def _send(settings, address, period, cutoff):
    query = f"date={cutoff}" if period == "day" else f"view=radar&period={period}&cutoff={cutoff}"
    url = f"https://www.alloyresearch.net/digest?{query}"
    label = LABELS[period]
    subject = f"AlloyResearch · {label}已发布 · {cutoff}"
    text = f"{label}已通过发布复核。请登录查看证据、数据缺口及适用范围。\n{url}"
    html = f"""<div lang="zh-CN" style="max-width:540px;margin:auto;padding:32px;color:#182139;background:#f5f7fb">
    <strong>AlloyResearch</strong> &nbsp; / &nbsp; {cutoff}<h2>{label}已发布</h2>
    <p>本期已通过发布复核。请登录查看证据、数据缺口及适用范围。</p>
    <p><a style="display:inline-block;padding:12px 22px;background:#16233d;color:white;border-radius:8px" href="{escape(url)}">阅读本期 →</a></p>
    <small>仅供研究参考。若非本人账户，请忽略此邮件。</small></div>"""
    msg = mail._build_message(settings, address, subject, html, text)
    try:
        mail._send_via_smtp(settings, msg, address)
    except smtplib.SMTPRecipientsRefused as exc:
        return "retry" if 400 <= exc.recipients.get(address, (0,))[0] < 500 else "failed"
    except smtplib.SMTPResponseException as exc:
        return "retry" if 400 <= exc.smtp_code < 500 else "failed"
    except Exception:
        return "uncertain"
    return "accepted"


def _drain(db, settings):
    d = ReportDelivery
    now = datetime.now(UTC)
    db.execute(
        update(d)
        .where(d.status == "sending", d.updated_at < now - timedelta(minutes=15))
        .values(status="uncertain", updated_at=now)
    )
    db.commit()
    for _ in range(30):
        row = db.scalar(
            select(d)
            .where(
                or_(
                    d.status == "pending",
                    and_(
                        d.status == "retry",
                        d.updated_at < now - timedelta(minutes=5),
                        d.attempts < 3,
                    ),
                )
            )
            .order_by(d.updated_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if row is None:
            return
        value = db.scalar(select(User.email).where(User.id == row.uid, User.is_active.is_(True)))
        address, key = _address(value)
        row.updated_at = datetime.now(UTC)
        if not address or key != row.address_hash or not _approved(db, row):
            row.status = "skipped"
            db.commit()
            continue
        identity = (row.period, row.cutoff, key)
        row.status = "sending"
        row.attempts += 1
        db.commit()
        result = _send(settings, address, *identity[:2])
        row = db.get(d, identity)
        row.status = "failed" if result == "retry" and row.attempts >= 3 else result
        row.updated_at = datetime.now(UTC)
        db.commit()


def dispatch_pending():
    if not enabled():
        return
    settings = get_settings()
    if not (
        settings.smtp_host
        and settings.smtp_user
        and settings.smtp_password
        and (settings.smtp_port == 465 or settings.smtp_use_tls)
    ):
        logger.warning("Report delivery paused: secure SMTP unavailable")
        return
    try:
        with SessionLocal() as db:
            _drain(db, settings)
    except Exception:
        logger.error("Report delivery interrupted; inspect outbox states")
