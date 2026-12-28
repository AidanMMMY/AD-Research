"""Owner opt-in, bounded topical conversations. No catch-up or blind retries."""

import logging
import os
from datetime import date, timedelta
from types import SimpleNamespace

from fastapi import HTTPException
from redis.exceptions import RedisError
from sqlalchemy import select

from app.core.redis_client import get_redis_client
from app.services.agent_forum import discussion, service
from app.services.digest.radar import SHANGHAI

log = logging.getLogger(__name__)
OPEN = (8, 13, 18)
HOURS = (8, 9, 10, 11, 13, 14, 15, 16, 18, 19, 20)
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


def choose(db, user, when, calls, started):
    # Follow only today's scheduler-authored threads, never manual or private drafts.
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
    if when.hour in OPEN:
        if calls + len(discussion.ROLES) > service.MAX_CALLS or started >= service.MAX_TOPICS:
            return None
        options = service.candidates_for(user, db)
        used = set(db.scalars(select(service.Topic.id).where(service.Topic.id.in_(options))))
        seen = {r["id"] for topic, _ in rows for r in topic.source["refs"]}
        # Two investment discussions and a more open evening conversation.
        preferred = when.hour != OPEN[-1]
        choices = [
            (key, src)
            for key, src in options.items()
            if key not in used
            and day - timedelta(days=7) <= date.fromisoformat(src["cutoff"]) <= day
            and all(ref["id"] not in seen for ref in src["refs"])
            and (not preferred or src["category"] == "专题")
        ]
        if choices:
            choices.sort(
                key=lambda item: (
                    (item[1]["category"] == "专题") != preferred,
                    -len(item[1]["refs"]),
                    discussion.fingerprint([day.isoformat(), item[0]]),
                )
            )
            return choices[0][0], "open", 0
        return None
    for topic, opened in rows:
        if opened.data.get("via") != "scheduler" or not topic.shared:
            continue
        entries = service.ledger(db, topic)
        # Stop the thread on abstention, rejection, failure or an uncertain outcome.
        if entries[-1].kind not in {"published", "accepted"}:
            continue
        if len(discussion.ROLES) <= len(service.posts(entries)) < len(discussion.TURNS):
            return topic.id, "reply", topic.version
    return None


def tick():
    when = service.now().astimezone(SHANGHAI)
    if when.hour not in HOURS or not service.enabled():
        return
    uid = os.environ["M3_TRIAL_USER_ID"].strip()
    if not uid.isdecimal() or not 0 < int(uid) <= 2147483647:
        return
    user = SimpleNamespace(id=int(uid))
    if not opted_in(user.id) or service.trial.state():
        return
    try:
        with service.SessionLocal() as db:
            service.require_owner(db, user)
            day, calls, started = service.totals(db)
            if day != when.date() or calls >= service.MAX_CALLS:
                return
            if db.scalar(select(service.Topic.id).filter_by(active=1)):
                return
            if not get_redis_client().set(
                PREFIX + when.strftime("slot:%Y%m%d%H"), "1", nx=True, ex=90000
            ):
                return
            task = choose(db, user, when, calls, started)
            if not task:
                return
            seq = service.command(db, user, *task, via="scheduler")
        if seq:
            service.run(task[0], seq)
    except (HTTPException, RedisError) as exc:
        log.info("Forum slot skipped (%s)", type(exc).__name__)
