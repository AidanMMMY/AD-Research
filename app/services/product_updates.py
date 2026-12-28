"""Friday product mail. No report generation or AI access.

'product' is an immutable edition plus a separate delivery namespace. All states
are prefixed so the research report worker cannot claim these rows. Preferences
are account-level 'upd_pref' rows, never a change to transactional email.
"""

import json
import logging
import os
import smtplib
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.core.database import SessionLocal
from app.models.digest import OpportunityEdition, ReportDelivery
from app.models.email_verification import PURPOSE_REGISTER, EmailVerification
from app.models.user import User
from app.services import transactional_email as mail
from app.services.digest.delivery import _address

logger = logging.getLogger(__name__)
SH = ZoneInfo("Asia/Shanghai")
ORIGIN = "https://www.alloyresearch.net"
PREFERENCES = ORIGIN + "/learning?updates=email"
MANIFEST = Path(__file__).resolve().parents[2] / "web/dist-image/release-editions.json"
TEMPLATES = Path(__file__).resolve().parents[1] / "templates/email"
PERIOD = "product"
PREF = "upd_pref"
MAX_ATTEMPTS = 3


def _preference_key(uid):
    # Stable account key: opting out survives a change of email address.
    return PREF, date(1970, 1, 1), sha256(f"product-account/{uid}".encode()).hexdigest()


def subscribed(db, uid):
    row = db.get(ReportDelivery, _preference_key(uid))
    return row is None or row.status == "pu_on"


def set_subscription(db, uid, enabled):
    db.execute(select(User.id).where(User.id == uid).with_for_update()).scalar_one()
    key = _preference_key(uid)
    row = db.get(ReportDelivery, key)
    if not row:
        row = ReportDelivery(period=PREF, cutoff=key[1], address_hash=key[2], uid=uid)
        db.add(row)
    row.status = "pu_on" if enabled else "pu_off"
    row.updated_at = datetime.now(UTC)
    db.commit()


def _internal(path):
    if not path.startswith("/") or path.startswith("//") or "\\" in path:
        return False
    if not path.isprintable() or any(c.isspace() for c in path):
        return False
    return not urlsplit(path).netloc


def issue_for(editions, cutoff, previous=()):
    """Use the previous Friday as a boundary so late Friday releases are not lost."""
    ids, items, seen = [], [], set()
    for edition in editions:
        published = date.fromisoformat(edition["date"])
        if not cutoff - timedelta(days=7) <= published <= cutoff or edition["id"] in previous:
            continue
        ids.append(edition["id"])
        for item in edition["items"]:
            if not all(item.get(k) for k in ("title", "description", "to", "action")):
                raise ValueError("Incomplete release entry")
            if not _internal(item["to"]):
                raise ValueError("Non-local release destination")
            # The newest announcement per destination supersedes older descriptions.
            if item["to"] in seen:
                continue
            seen.add(item["to"])
            items.append({**item, "date": published.isoformat()})
    return {"ids": ids, "items": items[:5], "total": len(items)}


def render(issue, cutoff):
    """Pure preview: no database, recipient information, or mail transport."""
    entries = issue["items"]
    if not entries or any(not _internal(item["to"]) for item in entries):
        raise ValueError("No safe release entries")
    subject = "AlloyResearch 本周更新 · " + entries[0]["title"]
    env = Environment(
        loader=FileSystemLoader(TEMPLATES), autoescape=True, undefined=StrictUndefined
    )
    html = env.get_template("product_updates.html").render(
        issue=issue,
        origin=ORIGIN,
        preferences=PREFERENCES,
        cutoff=cutoff.strftime("%Y.%m.%d"),
    )
    text = [subject, f"截至 {cutoff} · 北京时间"]
    for item in entries:
        text.append(
            f"{item['title']}\n{item['description']}\n{item['action']} {ORIGIN}{item['to']}"
        )
    text.append(f"登录后在「更新摘要」查看全部更新或停收功能周报。\n{PREFERENCES}")
    return subject, html, "\n\n".join(text)


def _recipients():
    # Exclude pending self-registration even if the registration switch later
    # changes. Legacy admin-managed addresses need not have a verification row.
    pending_registration = (
        select(EmailVerification.id)
        .where(EmailVerification.user_id == User.id, EmailVerification.purpose == PURPOSE_REGISTER)
        .exists()
    )
    return select(User.id, User.email).where(
        User.is_active.is_(True),
        User.email.is_not(None),
        or_(User.email_verified_at.is_not(None), ~pending_registration),
        or_(User.opening_status.is_(None), User.opening_status == "completed"),
    )


def _freeze(db, cutoff, path):
    frozen = db.get(OpportunityEdition, (PERIOD, cutoff))
    if frozen:
        return frozen.payload
    prior = db.get(OpportunityEdition, (PERIOD, cutoff - timedelta(days=7)))
    issue = issue_for(
        json.loads(path.read_text(encoding="utf-8")),
        cutoff,
        prior.payload["ids"] if prior else (),
    )
    if not issue["items"]:
        return None
    db.add(OpportunityEdition(period=PERIOD, cutoff=cutoff, payload=issue))
    try:
        # Only the winner can freeze both the edition and its audience.
        db.flush()
    except IntegrityError:
        db.rollback()
        if db.get(OpportunityEdition, (PERIOD, cutoff)):
            return None
        raise
    disabled = set(
        db.scalars(
            select(ReportDelivery.uid).where(
                ReportDelivery.period == PREF, ReportDelivery.status == "pu_off"
            )
        )
    )
    audience, excluded = {}, set()
    for uid, value in db.execute(_recipients().order_by(User.id)):
        _, key = _address(value)
        if key:
            audience.setdefault(key, uid)
            if uid in disabled:
                excluded.add(key)
    for key, uid in audience.items():
        if key not in excluded:
            db.add(
                ReportDelivery(
                    period=PERIOD, cutoff=cutoff, address_hash=key, uid=uid, status="pu_pending"
                )
            )
    db.commit()
    return issue


def _send(settings, address, contents):
    """One private SMTP transaction. A missing final ACK is never retried."""
    try:
        msg = mail._build_message(settings, address, *contents)
        mail._send_via_smtp(settings, msg, address)
    except smtplib.SMTPRecipientsRefused as exc:
        return "pu_retry" if 400 <= exc.recipients.get(address, (0,))[0] < 500 else "pu_failed"
    except smtplib.SMTPResponseException as exc:
        return "pu_retry" if 400 <= exc.smtp_code < 500 else "pu_failed"
    except Exception:
        return "pu_uncertain"
    return "pu_accepted"


def _deliver(db, settings, now, path=MANIFEST):
    cutoff = now.astimezone(SH).date()
    if cutoff.weekday() != 4 or now.astimezone(SH).time() < time(18, 15):
        return {}
    d = ReportDelivery
    db.execute(
        update(d)
        .where(
            d.period == PERIOD,
            d.status == "pu_sending",
            d.updated_at < now - timedelta(minutes=15),
        )
        .values(status="pu_uncertain", updated_at=now)
    )
    db.execute(
        update(d)
        .where(
            d.period == PERIOD,
            d.cutoff < cutoff,
            d.status.in_(["pu_pending", "pu_retry"]),
        )
        .values(status="pu_expired", updated_at=now)
    )
    db.commit()
    issue = _freeze(db, cutoff, path)
    if not issue:
        return {}
    contents = render(issue, cutoff)
    counts = {}
    for _ in range(20):
        row = db.scalar(
            select(d)
            .where(
                d.period == PERIOD,
                d.cutoff == cutoff,
                or_(
                    d.status == "pu_pending",
                    and_(
                        d.status == "pu_retry",
                        d.updated_at <= now - timedelta(minutes=10),
                        d.attempts < MAX_ATTEMPTS,
                    ),
                ),
            )
            .order_by(d.updated_at, d.uid)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if not row:
            break
        key = (PERIOD, cutoff, row.address_hash)
        uid = row.uid
        row.updated_at = now
        row.status = "pu_sending"
        db.commit()
        # Re-read after claiming. Never redirect a queued message to a new address.
        raw = db.execute(_recipients().where(User.id == uid)).first()
        address, fingerprint = _address(raw.email if raw else None)
        allowed = bool(address and fingerprint == key[2] and subscribed(db, uid))
        db.commit()  # No open transaction while waiting for SMTP.
        result = _send(settings, address, contents) if allowed else "pu_skipped"
        row = db.get(d, key)
        if allowed:
            row.attempts += 1
        if result == "pu_retry" and row.attempts >= MAX_ATTEMPTS:
            result = "pu_failed"
        row.status = result
        row.updated_at = now
        db.commit()
        counts[result] = counts.get(result, 0) + 1
    return counts


def dispatch_weekly_updates():
    """Schedule on Friday from 18:15 Shanghai, every five minutes until 23:55."""
    if os.getenv("PRODUCT_UPDATES_ENABLED") != "1":
        return
    settings = get_settings()
    if not (
        settings.smtp_host
        and settings.smtp_user
        and settings.smtp_password
        and (settings.smtp_port == 465 or settings.smtp_use_tls)
        and settings.frontend_base_url.rstrip("/").lower() in {ORIGIN, "https://alloyresearch.net"}
    ):
        logger.warning("Product updates paused: verify secure SMTP and site origin")
        return
    try:
        with SessionLocal() as db:
            counts = _deliver(db, settings, datetime.now(UTC))
        if counts:
            logger.info("Product update SMTP outcomes %s", counts)
    except Exception as exc:
        logger.error("Product update interrupted (%s)", type(exc).__name__)
        raise RuntimeError("Product update delivery interrupted") from None
