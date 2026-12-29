"""Member-facing forum projections. Operator events are not posts."""

from fastapi import HTTPException
from sqlalchemy import and_, func, select
from sqlalchemy.orm import aliased

from app.services.agent_forum.service import Entry, Topic, iso, protocol, published
from app.services.llm import trial

PAGE_SIZE = 16


def index(db, user, page=1, section="", query="", sort="active"):
    # A failed attempt, moderation event or change of visibility must not bump a topic.
    posts = (
        select(
            Entry.topic,
            func.min(Entry.seq).label("first"),
            func.max(Entry.seq).label("last"),
            func.count().label("size"),
        )
        .where(Entry.kind == "posted")
        .group_by(Entry.topic)
        .having(func.count() >= len(protocol.ROLES))
        .subquery()
    )
    title = Topic.source["question"].as_string()
    label = Topic.source["label"].as_string()
    category = Topic.source["category"].as_string()
    base = select(Topic.id).join(posts, posts.c.topic == Topic.id).where(Topic.shared.is_(True))
    if query.strip():
        base = base.where(title.icontains(query.strip(), autoescape=True))
    sections = db.execute(
        base.with_only_columns(label, func.count())
        .group_by(label)
        .order_by(func.count().desc(), label)
    ).all()
    if section:
        base = base.where(label == section)
    first, last = aliased(Entry), aliased(Entry)
    rows = db.execute(
        base.join(first, and_(first.topic == Topic.id, first.seq == posts.c.first))
        .join(last, and_(last.topic == Topic.id, last.seq == posts.c.last))
        .add_columns(
            title,
            label,
            category,
            posts.c.size,
            first.data["role"].as_string(),
            first.at,
            last.data["role"].as_string(),
            last.at,
        )
        .order_by((first.at if sort == "created" else last.at).desc(), Topic.id)
        .offset((page - 1) * PAGE_SIZE)
        .limit(PAGE_SIZE)
    )
    return {
        "owner": trial.owner(user),
        "sections": [{"name": name, "count": count} for name, count in sections],
        "total": sum(count for name, count in sections if not section or section == name),
        "page_size": PAGE_SIZE,
        "items": [
            {
                "id": key,
                "title": title,
                "label": label,
                "category": category,
                "replies": size - 1,
                "author": author,
                "created": iso(created),
                "latest": iso(latest),
                "last_author": role,
            }
            for key, title, label, category, size, author, created, role, latest in rows
        ],
    }


def thread(db, user, key):
    topic = db.scalar(select(Topic).where(Topic.id == key, published()))
    if not topic:
        raise HTTPException(404, "没有可阅读的讨论")
    posts = db.scalars(
        select(Entry)
        .where(Entry.topic == key, Entry.kind == "posted", Entry.seq <= topic.version)
        .order_by(Entry.seq)
    ).all()
    if len(posts) < len(protocol.ROLES):
        raise HTTPException(404, "没有可阅读的讨论")
    return {
        "id": key,
        "source": topic.source,
        "owner": trial.owner(user) and topic.owner == user.id,
        "posts": [dict(e.data, at=iso(e.at), seq=e.seq) for e in posts],
    }
