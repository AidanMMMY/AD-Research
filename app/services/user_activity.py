"""Small-team product usage. Retain category names only, no per-instrument identifiers."""

import logging
from collections import defaultdict
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.config import auth_settings
from app.models.user import User
from app.models.user_activity import UserActivity as Event
from app.services.session_policy import utc

log = logging.getLogger(__name__)
CN = ZoneInfo("Asia/Shanghai")
ACTIONS = ("favorite_add", "favorite_remove", "note_generated", "note_deleted")
ACTIVE = ("engaged", *ACTIONS)
AUTH = (
    "login",
    "login_failed",
    "login_blocked",
    "logout",
    "password_changed",
    "password_reset",
    "signup",
)
AREAS = ("工作台", "市场", "发现", "研究", "策略实验", "学习与助手", "运维", "管理")
RETENTION = 90


def record(db, uid, event, area="账号"):
    """Only call at a transaction boundary, after the business commit or a read-only denial."""
    try:
        db.add(Event(user_id=uid, event=event, area=area, at=datetime.now(UTC)))
        db.commit()
    except Exception:
        db.rollback()
        log.warning("activity insert unavailable: %s", event)


def sample(db, uid, event, area, now):
    # Aggregate concurrent tabs/devices into at most one sample per user and period.
    period = 60 if event == "engaged" else 10
    row = Event(user_id=uid, at=now, event=event, area=area, bucket=int(now.timestamp()) // period)
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        return False
    return True


def prune(db, now):
    ids = (
        select(Event.id)
        .where(Event.at < now - timedelta(days=RETENTION))
        .order_by(Event.at)
        .limit(2000)
    )
    db.query(Event).filter(Event.id.in_(ids)).delete(synchronize_session=False)


def _day(now):
    return now.astimezone(CN).date()


def summary(db, now, days, include_admin):
    """Distinct actors, never add daily uniques to get a weekly user count."""
    today = _day(now)
    start = today - timedelta(days=days - 1)
    since = min(start, today - timedelta(days=29))
    users = db.query(User.id, User.username, User.nickname, User.is_active, User.role).filter(
        User.username != auth_settings.DATA_API_USERNAME
    )
    if not include_admin:
        users = users.filter(User.role != "admin")
    people = {
        u.id: {
            "id": u.id,
            "name": u.nickname or u.username,
            "username": u.username,
            "enabled": u.is_active,
            "role": u.role,
            "days": 0,
            "views": 0,
            "minutes": 0,
            "actions": 0,
            "logins": 0,
            "failures": 0,
            "last": None,
        }
        for u in users
    }
    day = (
        func.date(func.timezone("Asia/Shanghai", Event.at))
        if db.get_bind().dialect.name == "postgresql"
        else func.date(Event.at, "+8 hours")
    )
    daily = {
        str(start + timedelta(days=i)): {"users": set(), "views": 0, "actions": 0}
        for i in range(days)
    }
    reach = defaultdict(set)
    active_days = defaultdict(set)
    areas = defaultdict(lambda: {"users": set(), "minutes": 0, "views": 0, "actions": 0})
    events = (
        db.query(Event.user_id, day, Event.event, Event.area, func.count(), func.max(Event.at))
        .filter(
            Event.at >= datetime.combine(since, time.min, CN).astimezone(UTC),
            Event.at <= now,
            Event.user_id.in_(list(people)),
        )
        .group_by(Event.user_id, day, Event.event, Event.area)
    )
    for uid, when, kind, area, n, latest in events:
        when = str(when)
        if kind in ACTIVE:
            reach[when].add(uid)
        if when not in daily:
            continue
        person = people[uid]
        if kind in ACTIVE:
            active_days[uid].add(when)
            daily[when]["users"].add(uid)
            areas[area]["users"].add(uid)
            stamp = utc(latest)
            if person["last"] is None or stamp > person["last"]:
                person["last"] = stamp
        if kind in ("login", "signup"):
            person["logins"] += n
        if kind in ("login_failed", "login_blocked"):
            person["failures"] += n
        if kind in ("view", *ACTIVE):
            metric = "views" if kind == "view" else "minutes" if kind == "engaged" else "actions"
            person[metric] += n
            areas[area][metric] += n
            if metric != "minutes":
                daily[when][metric] += n
    for uid, p in people.items():
        p["days"] = len(active_days[uid])

    def window(n):
        return len(set().union(*(reach[str(today - timedelta(days=i))] for i in range(n))))

    def counts(d):
        return [{**v, "label": k, "users": len(v["users"])} for k, v in d.items()]

    first = (
        db.query(func.min(Event.at))
        .filter(
            Event.user_id.in_(list(people)),
            Event.at <= now,
            Event.at >= now - timedelta(days=RETENTION),
        )
        .scalar()
    )
    return {
        "as_of": now,
        "first": utc(first) if first else None,
        "today": window(1),
        "week": window(7),
        "month": window(30),
        "active": len(active_days),
        "returning": sum(len(v) >= 2 for v in active_days.values()),
        "enabled": sum(p["enabled"] for p in people.values()),
        "people": list(people.values()),
        "areas": counts(areas),
        "trend": counts(daily),
    }


def purge_expired() -> None:
    from app.core.database import SessionLocal

    with SessionLocal() as db:
        prune(db, datetime.now(UTC))
        db.commit()
