"""A reminder address never grants authentication or password recovery."""

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.config import auth_settings
from app.core.rate_limit import _incr_with_ttl
from app.models.research_desk import DeskPreference
from app.models.user import User
from app.services.transactional_email import send_email


def allowance(uid: int, address: str) -> bool:
    mailbox = hashlib.sha256(address.encode()).hexdigest()
    for bucket, limit, ttl in [
        (f"wait:{uid}", 1, 60),
        (f"user:{uid}", 5, 3600),
        (f"address:{mailbox}", 3, 3600),
    ]:
        count, _ = _incr_with_ttl("desk:mail:" + bucket, ttl)
        if count > limit:
            return False
    return True


def _digest(uid: int, address: str, value: str) -> str:
    data = f"desk-otp:{uid}:{address}:{value}".encode()
    return hmac.digest(auth_settings.SECRET_KEY.encode(), data, "sha256").hex()


def issue(db: Session, uid: int, address: str) -> bool:
    db.query(User.id).filter_by(id=uid).with_for_update().one()
    pref = db.get(DeskPreference, uid) or DeskPreference(user_id=uid)
    code = f"{secrets.randbelow(1_000_000):06d}"
    pref.verification_hash = _digest(uid, address, code)
    pref.verification_expires = datetime.now(UTC) + timedelta(minutes=10)
    pref.remaining_attempts = 5
    db.add(pref)
    db.commit()
    return send_email(address, *render_desk_verification(code))


def clear_proof(pref):
    pref.remaining_attempts = pref.verification_hash = pref.verification_expires = None


def verify(db: Session, uid: int, address: str, code: str) -> bool:
    pref = db.query(DeskPreference).filter_by(user_id=uid).with_for_update().first()
    if not pref or not pref.verification_hash or not pref.verification_expires:
        return False
    expires = pref.verification_expires
    if not expires.tzinfo:
        expires = expires.replace(tzinfo=UTC)
    valid = (
        expires > datetime.now(UTC)
        and (pref.remaining_attempts or 0) > 0
        and hmac.compare_digest(pref.verification_hash, _digest(uid, address, code))
    )
    if valid:
        pref.verified_address = address
        pref.email_enabled = False
        clear_proof(pref)
    else:
        pref.remaining_attempts = (pref.remaining_attempts or 0) - 1
        if pref.remaining_attempts <= 0 or expires <= datetime.now(UTC):
            clear_proof(pref)
    db.commit()
    return valid


def render_desk_verification(code: str) -> tuple[str, str, str]:
    text = f"研究提醒邮箱验证码为 {code}，10 分钟内有效。仅用于验证提醒邮箱。请勿转发。如非本人操作请忽略。"
    return "AlloyResearch · 验证提醒邮箱", f"<p>{text}</p>", text
