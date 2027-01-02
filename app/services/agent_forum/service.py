"""One bounded, owner-requested round. A GET can never enqueue or resume work."""

import logging
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from app.core.database import SessionLocal
from app.models.agent_forum import ForumEntry as Entry
from app.models.agent_forum import ForumTopic as Topic
from app.models.user import User
from app.services.agent_forum import discussion as protocol
from app.services.agent_forum import material
from app.services.agent_forum.members import assign
from app.services.digest.radar import SHANGHAI
from app.services.llm import trial

log = logging.getLogger(__name__)
MAX_TOPICS = 12
MAX_CALLS = 96
STALE = timedelta(minutes=8)


def now():
    return datetime.now(UTC)


def iso(dt):
    return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).isoformat()


def enabled():
    return trial.workflows() and os.getenv("AGENT_FORUM_ENABLED", "1") == "1"


def require_owner(db, user):
    if not trial.owner(user) or not db.scalar(
        select(User.id).filter(
            User.id == user.id, User.is_active.is_(True), User.must_change_password.is_(False)
        )
    ):
        raise HTTPException(403, "仅订阅本人可操作")


def totals(db):
    day = now().astimezone(SHANGHAI).date()
    count = db.scalar(
        select(func.count()).select_from(Entry).filter(Entry.day == day, Entry.kind == "attempt")
    )
    topics = db.scalar(
        select(func.count()).select_from(Entry).filter(Entry.day == day, Entry.kind == "opened")
    )
    return day, count, topics


def append(db, topic, kind, data, day=None, slot=None):
    topic.version += 1
    topic.updated = now()
    db.add(
        Entry(
            topic=topic.id,
            seq=topic.version,
            kind=kind,
            at=topic.updated,
            data=data,
            day=day,
            slot=slot,
        )
    )


def ledger(db, topic):
    return list(db.scalars(select(Entry).filter_by(topic=topic.id).order_by(Entry.seq)))


def posts(entries):
    return [e.data for e in entries if e.kind == "posted"]


def expired(topic):
    return bool(topic.active) and datetime.fromisoformat(iso(topic.updated)) < now() - STALE


def read_topic(topic, user, entries):
    private = trial.owner(user) and topic.owner == user.id
    if not private and not topic.shared:
        raise HTTPException(404, "讨论不存在或未分享")
    return {
        "id": topic.id,
        "source": topic.source,
        "version": topic.version,
        "updated": iso(topic.updated),
        "shared": topic.shared,
        "mine": private,
        "running": bool(topic.active),
        "expired": expired(topic),
        "posts": [dict(e.data, at=iso(e.at), seq=e.seq) for e in entries if e.kind == "posted"],
        "history": (
            [
                {
                    **({} if e.kind == "posted" else e.data),
                    "kind": e.kind,
                    "at": iso(e.at),
                    "seq": e.seq,
                }
                for e in entries
            ]
            if private
            else []
        ),
    }


def published():
    # The flag and final post commit atomically. Require completeness even for legacy flags.
    count = (
        select(func.count())
        .select_from(Entry)
        .where(Entry.topic == Topic.id, Entry.kind == "posted")
        .correlate(Topic)
        .scalar_subquery()
    )
    return Topic.shared.is_(True) & (count >= len(protocol.ROLES))


def highlights(db):
    # Use the last published floor, excluding retries and operator actions.
    latest = (
        select(Entry.topic, func.max(Entry.seq).label("last"))
        .where(Entry.kind == "posted")
        .group_by(Entry.topic)
        .having(func.count() >= len(protocol.ROLES))
        .subquery()
    )
    rows = db.execute(
        select(Topic, Entry)
        .select_from(Topic)
        .join(latest, latest.c.topic == Topic.id)
        .join(Entry, (Entry.topic == Topic.id) & (Entry.seq == latest.c.last))
        .where(Topic.shared.is_(True))
        .order_by(Entry.at.desc(), Topic.id)
        .limit(3)
    )
    return [
        {
            "id": t.id,
            "title": t.source["question"],
            "label": t.source["label"],
            "role": entry.data.get("role"),
            "agent_id": entry.data.get("agent_id"),
            "at": iso(entry.at),
            "next": entry.data["next"] or entry.data["body"][:100],
            **({"comment": True} if not entry.data["next"] else {}),
        }
        for t, entry in rows
    ]


def board(db, user, page=1, focus=None):
    owner = trial.owner(user)
    scope = published()
    if owner:
        scope = scope | (Topic.owner == user.id)
    page_size = 16
    rows = list(
        db.scalars(
            select(Topic)
            .where(scope)
            .order_by(Topic.updated.desc(), Topic.id)
            .offset((page - 1) * page_size)
            .limit(page_size + 1)
        )
    )
    more = len(rows) > page_size
    rows = rows[:page_size]
    if focus and all(t.id != focus for t in rows):
        target = db.scalar(select(Topic).where(scope, Topic.id == focus))
        if target:
            rows.append(target)
    groups = {t.id: [] for t in rows}
    if groups:
        for entry in db.scalars(select(Entry).where(Entry.topic.in_(groups)).order_by(Entry.seq)):
            groups[entry.topic].append(entry)
    result = {
        "owner": owner,
        "free_glm": protocol.public_tools.glm_enabled(),
        "topics": [
            read_topic(t, user, [e for e in groups[t.id] if e.seq <= t.version]) for t in rows
        ],
        "choices": [],
        "more": more,
    }
    if owner:
        from app.services.agent_forum.automation import opted_in

        result["automatic"] = opted_in(user.id)
        for topic in result["topics"]:
            if topic["mine"]:
                topic["next_needs_glm"] = needs_glm(
                    len(topic["posts"]),
                    topic["id"],
                    topic["version"] + 1,
                    panel=panel_for(groups[topic["id"]]),
                )
        day, count, started = totals(db)
        options = candidates_for(user, db)
        taken = set(db.scalars(select(Topic.id).where(Topic.id.in_(options))))
        result.update(
            choices=[dict(id=k, **v) for k, v in options.items() if k not in taken],
            available=enabled(),
            glm_gate=protocol.public_tools.glm_gate(),
            subscription_gate=trial.state(),
            gate_checked_at=iso(now()),
            day=day.isoformat(),
            calls_limit=MAX_CALLS,
            topics_limit=MAX_TOPICS,
            calls_left=max(0, MAX_CALLS - count),
            topics_left=max(0, MAX_TOPICS - started),
        )
    return result


def candidates_for(user, db):
    return {protocol.fingerprint([user.id, k])[:32]: v for k, v in material.screened(db, protocol.candidates(db)).items()}


def commit(db):
    try:
        db.commit()
    except (IntegrityError, StaleDataError) as exc:
        db.rollback()
        raise HTTPException(409, "讨论状态已变更，请刷新查看") from exc


def scheduled_dual(started):
    """Normal rotation when the free endpoint is healthy."""
    return started % 2 == 1


def glm_pressure(db):
    """Only real, consecutive forum responses affect future scheduled admissions."""
    if not protocol.public_tools.glm_enabled():
        return False
    stamp = now()
    rows = db.execute(
        select(Entry.kind, Entry.data)
        .where(
            Entry.at.between(stamp - timedelta(hours=4), stamp),
            Entry.kind.in_(("accepted", "rejected", "unavailable", "abstained")),
            Entry.data["plan"].as_string() == "GLM free API",
            Entry.data["http"].as_string().is_not(None),
        )
        .order_by(Entry.at.desc(), Entry.seq.desc())
        .limit(2)
    ).all()
    return len(rows) == 2 and all(
        kind == "unavailable"
        and data.get("http") == 429
        and data.get("provider_code") == "1305"
        and data.get("requested") == protocol.public_tools.MODEL
        for kind, data in rows
    )


def scheduled_panel(db, started):
    # GLM is restricted to headlines. Commit the existing pair of body-capable
    # workflows at admission, never switch providers after an attempted seat.
    if material.required():
        return "verified_body"
    if scheduled_dual(started):
        return "rotation"
    if glm_pressure(db) and protocol.public_tools.glm_gate().get("state") in (None, "cooldown"):
        return "glm_429_1305"
    return None


def panel_for(entries):
    if not entries or entries[0].kind != "opened":
        return "standard"
    opening = entries[0].data
    if opening.get("panel") != "dual":
        return "standard"
    return "verified_body" if opening.get("panel_reason") == "verified_body" else "dual"


def needs_glm(index, key, seq, *, panel="standard"):
    if panel == "verified_body":
        return False
    # The first two seats are inseparable at admission: don't spend the
    # opener if its blind second voice is known to be blocked.
    if index <= 1:
        return panel == "standard"
    return protocol.speaker(index, [key, seq])[0] == "跨界观察员"


def _gate(index, key, seq, *, panel="standard"):
    gate = trial.state()
    if not gate and needs_glm(index, key, seq, panel=panel):
        return "GLM", protocol.public_tools.glm_gate()
    return "MiniMax", gate


def check_gate(index, key, seq, *, panel="standard"):
    name, gate = _gate(index, key, seq, panel=panel)
    if not gate:
        return
    wait = gate.get("retry_after")
    if wait:
        raise HTTPException(
            429,
            f"{name} 暂停中，至少 {wait} 秒后再试。本次未请求模型。",
            headers={"Retry-After": str(wait)},
        )
    raise HTTPException(503, f"{name} 席位暂不可用，本次未请求模型。")


def command(db, user, key, action, version, via="web"):
    require_owner(db, user)
    t = db.scalar(select(Topic).filter_by(id=key).with_for_update())
    if t and t.owner != user.id:
        raise HTTPException(403, "无权操作")
    if t and action == "open":
        return None  # A duplicate submission can never re-run a topic.
    if (not t and action != "open") or (t.version if t else 0) != version:
        raise HTTPException(409, "讨论状态已变更，请刷新查看")
    if t and action == "interrupt" and expired(t):
        t.active = None
        append(db, t, "unknown", {"via": via})
        commit(db)
        return None
    if t and (t.active or action == "interrupt"):
        raise HTTPException(409, "该轮仍在执行或等待确认")
    if action not in ("open", "resume", "reply"):
        raise HTTPException(409, "完整讨论已统一为站内可见，请刷新")
    if not enabled():
        raise HTTPException(503, "论坛生成暂不可用，未切换其他计费路径")
    if db.scalar(select(Topic.id).filter_by(active=1)):
        raise HTTPException(409, "已有讨论在进行，请先查看该轮状态")
    day, calls, started = totals(db)
    if calls >= MAX_CALLS or (not t and started >= MAX_TOPICS):
        raise HTTPException(429, "今日论坛预算已用完")
    if not t:
        source = candidates_for(user, db).get(key)
        if not source:
            raise HTTPException(409, "选题已更新，请重新选择")
        reason = scheduled_panel(db, started) if via == "scheduler" else None
        dual = reason is not None
        panel = "dual" if dual else "standard"
        check_gate(0, key, 1, panel=panel)
        docs = material.documents(db, [source])
        reading = material.pin(source, docs)
        if material.required() and not material.current(source,reading,docs):
            raise HTTPException(409,"没有通过核验的正文，暂不开题")
        t = Topic(id=key, source=source, owner=user.id, version=0, shared=False)
        db.add(t)
        append(
            db,
            t,
            "opened",
            {
                "via": via,
                "source_hash": protocol.fingerprint(source),
                "reading": reading,
                "protocol": protocol.VERSION,
                "panel": panel,
                "panel_reason": reason or "standard",
            },
            day,
        )
    else:
        entries = ledger(db, t)
        index = len(posts(entries))
        if (material.required() or panel_for(entries) == "verified_body") and not material.current(
            t.source, entries[0].data.get("reading"), material.documents(db,[t.source])
        ):
            raise HTTPException(409,"原始材料未通过当前正文核验，已暂停续帖")
        if action == "reply":
            if not t.shared or index < len(protocol.ROLES):
                raise HTTPException(409, "当前讨论无法追加回复")
        elif t.shared or index >= len(protocol.ROLES):
            raise HTTPException(409, "本轮已结束")
        check_gate(index, key, t.version + 1, panel=panel_for(entries))
        append(db, t, "reply" if action == "reply" else "resumed", {"via": via})
    t.active = 1
    seq = t.version
    if action == "open":
        try:
            db.flush([t])
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(409, "另一轮讨论已开始，请刷新") from exc
    commit(db)
    return seq


def _turn(key, seq):
    with SessionLocal() as db:
        t = db.scalar(select(Topic).filter_by(id=key).with_for_update())
        if not t or t.version != seq or not t.active or expired(t):
            return None
        owner = SimpleNamespace(id=t.owner)
        day, count, _ = totals(db)
        entries = ledger(db, t)
        previous = posts(entries)
        automatic = next(
            e.data.get("via") == "scheduler"
            for e in reversed(entries)
            if e.kind in {"opened", "resumed", "reply"}
        )
        source = t.source
        seat = protocol.speaker(len(previous), [key, seq])
        role, kind, _ = seat
        panel = panel_for(entries)
        strict = material.required() or panel == "verified_body"
        free = protocol.public_tools.glm_enabled() and len(previous) > 0 and needs_glm(
            len(previous), key, seq, panel=panel
        )
        choices = []
        snapshots = []
        if automatic and len(previous) >= len(protocol.ROLES):
            from app.services.agent_forum.automation import eligible

            for candidate, history, target_panel in eligible(db, owner, with_panel=True):
                # A legacy headlines-only guest cannot be redirected into a
                # discussion advertised as requiring primary text.
                if target_panel == "verified_body" and (free or not strict):
                    continue
                if candidate.id != key:
                    snapshots.append((candidate.id, candidate.version))
                    choices.append((candidate.source, history))
                if len(choices) >= 2:
                    break
        identity, seat = assign(source, previous, seat, choices)
        role = seat[0] if identity else previous[0].get("role", role)
        meta = {
            **identity,
            "role": role,
            "turn": len(previous) + 1,
            "workflow": kind,
            "protocol": protocol.VERSION,
            "release": os.getenv("GIT_SHA", "unknown")[:40],
            "plan": "GLM free API" if free else "MiniMax Token Plan",
            "blind": len(previous) == 1,
        }
        if automatic and entries[-1].kind == "resumed" and entries[-2].kind == "rejected":
            meta["correction"] = entries[-2].data.get("validation")
        try:
            require_owner(db, owner)
            allowed = enabled()
            if automatic:
                from app.services.agent_forum.automation import opted_in

                allowed = allowed and opted_in(t.owner)
        except HTTPException:
            allowed = False
        if not allowed or count >= MAX_CALLS:
            t.active = None
            append(db, t, "budget" if allowed else "unavailable", meta)
            commit(db)
            return None
        # Recheck on every seat after the preceding HTTP request. A local
        # pause does not consume an attempt or expose the unfinished round.
        gate_name, gate = _gate(len(previous), key, seq, panel=panel)
        if gate:
            t.active = None
            append(
                db,
                t,
                "cooldown" if gate.get("retry_after") else "unavailable",
                {
                    **meta,
                    "deferred": True,
                    "gate_provider": gate_name,
                    "gate": gate.get("state"),
                    "cooldown": gate.get("retry_after"),
                },
            )
            commit(db)
            return None
        if strict:
            frozen = entries[0].data.get("reading")
            approved = material.documents(db,[source,*(s for s,_ in choices)])
            if not material.current(source,frozen,approved):
                t.active = None
                append(db,t,"material_invalid",{"turn":len(previous)+1})
                commit(db)
                return None
        if not free:
            pin = next((e.data.get("reading") for e in entries if e.kind == "opened"), None)
            other_pins = {}
            if snapshots:
                other_pins = {
                    topic: data.get("reading")
                    for topic, data in db.execute(
                        select(Entry.topic, Entry.data).where(
                            Entry.topic.in_([k for k, _ in snapshots]), Entry.kind == "opened"
                        )
                    )
                }
            if pin or any(other_pins.values()):
                docs = approved if strict else material.documents(db, [source, *(s for s, _ in choices)])
                source, remaining = material.packet(source, pin, docs, material.MAX_CHARS)
                if strict and not all(ref.get("_text") for ref in source["refs"]):
                    t.active = None
                    append(db, t, "material_invalid", {"turn": len(previous) + 1})
                    commit(db)
                    return None
                for i, (other, history) in enumerate(choices):
                    other, remaining = material.packet(
                        other, other_pins.get(snapshots[i][0]), docs, remaining
                    )
                    choices[i] = (other, history)
                if strict:
                    keep = [i for i,(other,_) in enumerate(choices)
                            if all(r.get("_text") for r in other["refs"])]
                    choices = [choices[i] for i in keep]
                    snapshots = [snapshots[i] for i in keep]
                meta["article_chars"] = material.MAX_CHARS - remaining
        append(db, t, "attempt", dict(meta), day, count + 1)
        attempt = t.version
        commit(db)
    # No SQL transaction is held during a network call.
    post = None
    try:
        outcome, post = protocol.speak(owner, source, previous, meta, seat, choices)
    except trial.SlotDeferred as exc:
        outcome = exc.reason
    except trial.TrialPaused:
        outcome = "paused"
    except Exception:
        outcome = "unknown"
    with SessionLocal() as db:
        t = db.scalar(select(Topic).filter_by(id=key).with_for_update())
        if not t or t.version != attempt or not t.active:
            return None
        # A single leased attempt may select another public thread. Commit the
        # handoff and post together, never spend a second attempt on routing.
        chosen = post.pop("_thread", 1) if post else 1
        if post and post.get("reply_to") and identity:
            history = previous if chosen == 1 else choices[chosen - 2][1]
            if history[post["reply_to"] - 1].get("agent_id") == identity["agent_id"]:
                post, outcome, chosen = None, "rejected", 1
                meta["validation"] = "self_reply"
        if chosen != 1:
            dest, version = snapshots[chosen - 2]
            target = db.scalar(
                select(Topic).filter_by(id=dest, owner=t.owner, shared=True).with_for_update()
            )
            if not target or target.version != version or target.active:
                post, outcome = None, "rejected"
            else:
                previous = choices[chosen - 2][1]
                meta["turn"] = len(previous) + 1
                append(db, t, "redirected", {**meta, "attempt": attempt, "destination": dest})
                t.active = None
                t = target
                append(
                    db, t, "reply", {"via": "scheduler", "from_topic": key, "from_attempt": attempt}
                )
                meta["origin"] = key
        if post:
            post.update(
                **identity,
                role=role,
                model=meta["model"],
                turn=len(previous) + 1,
                reply_to=post.get("reply_to", len(previous) if len(previous) >= 2 else None),
                revises=1 if len(previous) == 3 else None,
                protocol=protocol.VERSION,
            )
            append(db, t, "posted", post)
        append(db, t, "accepted" if post else outcome, {**meta, "attempt": attempt})
        more = post is not None and len(previous) + 1 < len(protocol.ROLES)
        if post and not more and not t.shared:
            t.shared = True
            append(db, t, "published", {"via": "completion"})
        t.active = 1 if more else None
        seq = t.version
        commit(db)
        return seq if more else None


def run(key, seq):
    """A restarted process never guesses whether a remote call was completed."""
    try:
        for _ in protocol.ROLES:
            if not seq:
                return
            seq = _turn(key, seq)
    except Exception as exc:
        log.error("Forum round left pending for review (%s)", type(exc).__name__)
