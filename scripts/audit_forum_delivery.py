"""Read-only Shanghai-day forum evidence for operations.

python -m scripts.audit_forum_delivery [YYYY-MM-DD]
No model, Redis mutation, raw prompts, post text, thread IDs or account data.
Visibility is as of the audit. A fourth posted floor marks completion, even if
the topic opened the day before. Count later replies separately.
"""

import json
import sys
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import func, select, text

from app.models.agent_forum import ForumEntry as Entry
from app.models.agent_forum import ForumTopic as Topic
from app.services.agent_forum import discussion, service


def audit(db, day):
    start = datetime.combine(day, time.min, tzinfo=service.SHANGHAI).astimezone(UTC)
    end = start + timedelta(days=1)
    when = (Entry.at >= start) & (Entry.at < end)
    counts = Counter(
        dict(db.execute(select(Entry.kind, func.count()).where(when).group_by(Entry.kind)).all())
    )
    # Restrict this scan to public threads with actual activity in the window.
    active = select(Entry.topic).where(when, Entry.kind == "posted").distinct()
    rows = db.execute(
        select(
            Entry.topic,
            Entry.at,
            Entry.data["agent_id"].as_string(),
            Entry.data["model"].as_string(),
        )
        .join(Topic, Topic.id == Entry.topic)
        .where(service.published(), Entry.topic.in_(active), Entry.kind == "posted", Entry.at < end)
        .order_by(Entry.topic, Entry.seq)
    )
    floors = defaultdict(int)
    speakers, models = set(), set()
    completed = replies = visible = 0
    for key, at, speaker, model in rows:
        floors[key] += 1
        if (at if at.tzinfo else at.replace(tzinfo=UTC)) < start:
            continue
        visible += 1
        completed += floors[key] == len(discussion.ROLES)
        replies += floors[key] > len(discussion.ROLES)
        if speaker:
            speakers.add(speaker)
        if model:
            models.add(model)
    return {
        "day": day.isoformat(),
        "opened": counts["opened"],
        "attempts": counts["attempt"],
        "accepted_including_drafts": counts["accepted"],
        "rejected": counts["rejected"],
        "unavailable": counts["unavailable"],
        "resumed": counts["resumed"],
        "completed_currently_visible": completed,
        "visible_floors_written": visible,
        "followups_after_panel": replies,
        "distinct_visible_agent_ids": len(speakers),
        "distinct_visible_models": len(models),
    }


if __name__ == "__main__":
    day = (
        date.fromisoformat(sys.argv[1])
        if len(sys.argv) > 1
        else datetime.now(service.SHANGHAI).date()
    )
    with service.SessionLocal() as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout = '5s'"))
        print(json.dumps(audit(db, day)))
