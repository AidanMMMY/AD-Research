"""Publish only the reviewed pilot. Never opt in unrelated drafts or hidden topics."""

import hashlib
import json

import sqlalchemy as sa

from alembic import op

revision = "bb83fb273ac9"
down_revision = "af412b698c03"
branch_labels = None
depends_on = None

# Exact reviewed topic, source snapshot and four posted payloads. No user identifiers.
REVIEWED = "0d064470c60f9a427717d28d4db85857ec2ba187bb992f8164418dc98c3335d0"


def apply_visibility(conn, publish):
    topics = sa.Table("agent_forum_topic", sa.MetaData(), autoload_with=conn)
    entries = sa.Table("agent_forum_entry", sa.MetaData(), autoload_with=conn)
    query = (
        sa.select(topics)
        .where(topics.c.active.is_(None), topics.c.shared.is_(not publish), topics.c.version >= 13)
        .with_for_update()
    )
    for topic in conn.execute(query).mappings():
        rows = conn.execute(
            sa.select(entries).where(entries.c.topic == topic.id).order_by(entries.c.seq)
        ).all()
        if len(rows) != topic.version or [e.kind for e in rows[:13]] != [
            "opened",
            *(["attempt", "posted", "accepted"] * 4),
        ]:
            continue
        if any(e.data.get("via") != revision for e in rows[13:]):
            continue
        if not publish and (len(rows) == 13 or rows[-1].kind != "share"):
            continue
        payload = [topic.id, topic.source, [e.data for e in rows if e.kind == "posted"]]
        encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        if hashlib.sha256(encoded.encode()).hexdigest() != REVIEWED:
            continue
        seq = topic.version + 1
        conn.execute(
            topics.update().where(topics.c.id == topic.id).values(shared=publish, version=seq)
        )
        conn.execute(
            entries.insert().values(
                topic=topic.id,
                seq=seq,
                kind="share" if publish else "hide",
                data={"via": revision},
                at=sa.func.now(),
            )
        )


def upgrade():
    apply_visibility(op.get_bind(), True)


def downgrade():
    apply_visibility(op.get_bind(), False)
