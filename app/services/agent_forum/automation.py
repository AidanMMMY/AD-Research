"""Owner opt-in, bounded topical conversations. No catch-up or blind retries."""

import logging
import os
from datetime import date, datetime, timedelta
from types import SimpleNamespace

from fastapi import HTTPException
from redis.exceptions import RedisError
from sqlalchemy import select

from app.core.redis_client import get_redis_client
from app.services.agent_forum import discussion, members, service
from app.services.digest.radar import SHANGHAI

log = logging.getLogger(__name__)
MINUTES = (13, 28, 43, 58)
OPEN_GAP = timedelta(minutes=105)
REPLY_GAP = timedelta(minutes=30)
PREFIX = "forum:auto:v1:"


def opted_in(uid):
    try:
        return get_redis_client().get(PREFIX + str(uid)) == "on"
    except RedisError:
        return None


def configure(db, user, enable):
    service.require_owner(db, user)
    if enable and not service.enabled():
        raise HTTPException(503, "论坛生成暂不可用")
    try:
        get_redis_client().set(PREFIX + str(user.id), "on" if enable else "off")
    except RedisError as exc:
        raise HTTPException(503, "未确认自动讨论设置，请刷新核对") from exc
    log.info("Forum automation enabled=%s for subscription owner", enable)
    return {"automatic": enable}


def _ready_for_new_reply(items):
    """Only called for already published threads. Never resume a draft here."""
    if not items:
        return False
    last = items[-1]
    elapsed = service.now() - datetime.fromisoformat(service.iso(last.at))
    if last.kind in {"published", "accepted"}:
        return elapsed >= REPLY_GAP
    if last.kind == "share":
        # The pilot was made visible by the reviewed, fingerprint-pinned migration.
        return last.data.get("via") == "bb83fb273ac9"
    if last.kind in {"abstained", "redirected"}:
        return elapsed >= timedelta(hours=3)

    # A *new* scheduled reply is allowed after a known, unsuccessful scheduled
    # turn. Never guess the outcome of an unknown call or retry manual work.
    if (
        len(items) < 3
        or items[-3].kind != "reply"
        or items[-3].data.get("via") != "scheduler"
        or items[-2].kind != "attempt"
        or last.data.get("attempt") != items[-2].seq
    ):
        return False
    if last.kind in {"busy", "cooldown"}:
        return elapsed >= REPLY_GAP
    if last.kind == "rejected" and last.data.get("validation"):
        return elapsed >= timedelta(days=1)
    if (
        last.kind == "unavailable"
        and last.data.get("plan") == "GLM free API"
        and last.data.get("http") == 429
        and last.data.get("provider_code") == "1305"
    ):
        delay = last.data.get("cooldown")
        return (
            type(delay) is int
            and delay > 0
            and elapsed.total_seconds() >= max(3 * 3600, delay)
            and discussion.public_tools.glm_enabled()
            and not discussion.public_tools.glm_gate()
        )
    return False


def eligible(db, user, *, with_panel=False):
    """Only the owner's published public-reference threads can enter the shortlist."""
    rows = db.scalars(
        select(service.Topic)
        .where(service.Topic.owner == user.id, service.published(), service.Topic.active.is_(None))
        .order_by(service.Topic.updated.desc(), service.Topic.id)
        .limit(12)
    ).all()
    from app.services.agent_forum import material

    docs = material.documents(db,[r.source for r in rows]) if material.required() else {}
    # Offer the least recently attempted of the active conversations first.
    for topic in reversed(rows):
        items = service.ledger(db, topic)
        if material.required() and (not items or not material.current(
            topic.source,items[0].data.get("reading"),docs
        )):
            continue
        if not _ready_for_new_reply(items):
            continue
        candidate = (topic, service.posts(items))
        yield (*candidate, service.panel_for(items)) if with_panel else candidate


def _correctable(entries, turn):
    """Known completed response only. Never resume moderation or transport failures here."""
    if len(entries) < 2 or not 2 <= turn <= len(discussion.ROLES):
        return False
    attempt, last = entries[-2:]
    data = last.data
    return (
        last.kind == "rejected"
        and attempt.kind == "attempt"
        and data.get("attempt") == attempt.seq
        and data.get("turn") == turn == attempt.data.get("turn")
        and data.get("protocol") == discussion.VERSION
        and data.get("http") == 200
        and data.get("result") == "ok"
        and data.get("finish") == "stop"
        and data.get("validation") in discussion.CORRECTIONS
    )


def _deferred_round(db, rows, calls):
    """Use one later reply slot for a known deferral, never replay an uncertain call."""
    for topic, opening in rows:
        if topic.shared or topic.active or opening.data.get("via") != "scheduler":
            continue
        entries = service.ledger(db, topic)
        if any(e.kind == "resumed" for e in entries):
            continue  # At most one continuation, including any manual intervention.
        from app.services.agent_forum import material
        if material.required() and not material.current(
            topic.source,opening.data.get("reading"),material.documents(db,[topic.source])
        ):
            continue
        last = entries[-1]
        remaining = len(discussion.ROLES) - len(service.posts(entries))
        if not 0 < remaining <= service.MAX_CALLS - calls:
            continue
        repair = _correctable(entries, len(discussion.ROLES) - remaining + 1)
        if not repair and last.kind not in {"busy", "cooldown"} and not (
            last.kind == "unavailable"
            and last.data.get("plan") == "GLM free API"
            and last.data.get("http") == 429
            and last.data.get("provider_code") == "1305"
        ):
            continue
        if last.data.get("plan") == "GLM free API" and not discussion.public_tools.glm_enabled():
            continue
        delay = max(last.data.get("cooldown") or 0, 1800 if repair else 0)
        if service.now() < datetime.fromisoformat(service.iso(last.at)) + timedelta(seconds=delay):
            continue
        if (
            remaining >= 3
            and service.panel_for(entries) == "standard"
            and (discussion.public_tools.glm_gate() or service.glm_pressure(db))
        ):
            continue
        return topic.id, "resume", topic.version
    return None


def _reserve_for_later(when, started):
    """Keep one reply per half-hour and one opening per two hours feasible.

    Count only future opportunities today. Unused capacity is released automatically,
    including the final half-hour. Manual work and resumptions keep their priority.
    """
    remaining = 2 * (23 - when.hour) + int(when.minute < 30)
    openings = min(max(service.MAX_TOPICS - started, 0), (remaining + 3) // 4)
    return remaining + openings * len(discussion.ROLES)


def choose(db, user, when, calls, started, launch=False):
    day = when.date()
    rows = db.execute(
        select(service.Topic, service.Entry)
        .join(service.Entry, service.Topic.id == service.Entry.topic)
        .where(
            service.Topic.owner == user.id,
            service.Entry.day == day,
            service.Entry.kind == "opened",
        )
        .order_by(service.Entry.at.desc())
    ).all()
    if not launch and (task := _deferred_round(db, rows, calls)):
        return task
    latest = db.scalar(
        select(service.Entry.at)
        .where(service.Entry.kind == "opened")
        .order_by(service.Entry.at.desc())
        .limit(1)
    )
    due = latest is None or when - datetime.fromisoformat(service.iso(latest)) >= OPEN_GAP
    if (
        (launch or (when.minute in (13, 43) and due))
        and calls + len(discussion.ROLES) <= service.MAX_CALLS
        and started < service.MAX_TOPICS
        and (service.scheduled_panel(db, started) or not discussion.public_tools.glm_gate())
    ):
        options = service.candidates_for(user, db)
        used = set(db.scalars(select(service.Topic.id).where(service.Topic.id.in_(options))))
        recent = db.scalars(
            select(service.Topic.source)
            .join(service.Entry, service.Topic.id == service.Entry.topic)
            .where(
                service.Topic.owner == user.id,
                service.Entry.kind == "opened",
                service.Entry.day >= day - timedelta(days=6),
            )
        ).all()
        seen = {r["id"] for src in recent for r in src["refs"]}
        titles = {discussion.clean(r["title"]) for src in recent for r in src["refs"]}
        preferred = ("专题", "要闻", "专题", "自由分享")[started % 4]
        choices = [
            (key, src)
            for key, src in options.items()
            if key not in used
            and day - timedelta(days=7) <= date.fromisoformat(src["cutoff"]) <= day
            and all(
                ref["id"] not in seen and discussion.clean(ref["title"]) not in titles
                for ref in src["refs"]
            )
        ]
        if choices:
            from app.services.agent_forum import material

            docs = material.documents(db, [src for _, src in choices])
            covered = {members.lead(t.source) for t, _ in rows}
            choices.sort(
                key=lambda item: (
                    -len(material.pin(item[1], docs)),
                    item[1]["category"] != preferred,
                    members.lead(item[1]) in covered,
                    -len(item[1]["refs"]),
                    discussion.fingerprint([day.isoformat(), item[0]]),
                )
            )
            return choices[0][0], "open", 0
    if launch or service.MAX_CALLS - calls <= _reserve_for_later(when, started):
        return None
    for topic, history, panel in eligible(db, user, with_panel=True):
        if (
            service.needs_glm(len(history), topic.id, topic.version + 1, panel=panel)
            and (discussion.public_tools.glm_gate() or service.glm_pressure(db))
        ):
            continue
        return topic.id, "reply", topic.version
    return None


def tick(*, launch=False):
    when = service.now().astimezone(SHANGHAI)
    if (not launch and when.minute not in MINUTES) or not service.enabled():
        return
    uid = os.environ["M3_TRIAL_USER_ID"].strip()
    if not uid.isdecimal() or not 0 < int(uid) <= 2147483647:
        return
    user = SimpleNamespace(id=int(uid))
    consent = opted_in(user.id)
    if not consent:
        log.info("Forum slot skipped reason=%s", "disabled" if consent is False else "unknown")
        return
    if gate := service.trial.state():
        log.info("Forum slot skipped reason=%s wait=%s", gate.get("state"), gate.get("retry_after"))
        return
    try:
        with service.SessionLocal() as db:
            service.require_owner(db, user)
            day, calls, started = service.totals(db)
            if day != when.date() or calls >= service.MAX_CALLS:
                log.info("Forum slot skipped reason=budget_or_rollover calls=%s", calls)
                return
            if db.scalar(select(service.Topic.id).filter_by(active=1)):
                log.info("Forum slot skipped reason=active_round")
                return
            redis = get_redis_client()
            if redis.exists("lock:daily_digest", service.trial.PREFIX + "inflight"):
                log.info("Forum slot skipped reason=priority_work")
                return
            if not redis.set(PREFIX + when.strftime("slot:%Y%m%d%H%M"), "1", nx=True, ex=90000):
                return
            task = choose(db, user, when, calls, started, launch=launch)
            if not task:
                log.info("Forum slot skipped reason=no_eligible_topic calls=%s", calls)
                return
            seq = service.command(db, user, *task, via="scheduler")
        if seq:
            log.info("Forum slot started action=%s prior_attempts=%s", task[1], calls)
            service.run(task[0], seq)
    except (HTTPException, RedisError) as exc:
        log.info(
            "Forum slot skipped reason=%s status=%s",
            type(exc).__name__,
            getattr(exc, "status_code", None),
        )
