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
            Entry.data["source"].as_integer(),
            Entry.data["quote"].as_string(),
            Entry.data["body_quote"].as_string().is_not(None),
            Topic.source,
        )
        .join(Topic, Topic.id == Entry.topic)
        .where(service.published(), Entry.topic.in_(active), Entry.kind == "posted", Entry.at < end)
        .order_by(Entry.topic, Entry.seq)
    )
    floors = defaultdict(int)
    speakers, models = set(), set()
    completed = replies = visible = 0
    pairs = defaultdict(list)
    cited, citing = set(), set()
    separate_models = separate_titles = separate_feeds = single = grounded = 0
    article_quotes = 0
    for key, at, speaker, model, index, quote, has_body, source in rows:
        floors[key] += 1
        title = feed = None
        refs = source.get("refs") or []
        if isinstance(index, int) and 1 <= index <= len(refs):
            raw = refs[index - 1].get("title") or ""
            if quote and quote in raw:
                title = discussion.clean(raw)
                feed = refs[index - 1].get("source")
        if floors[key] <= 2:
            pairs[key].append((model, title, feed))
        if (at if at.tzinfo else at.replace(tzinfo=UTC)) < start:
            continue
        visible += 1
        article_quotes += bool(title and has_body)
        completed += floors[key] == len(discussion.ROLES)
        if floors[key] == len(discussion.ROLES):
            first, second = pairs[key]
            separate_models += bool(first[0] and second[0] and first[0] != second[0])
            separate_titles += bool(first[1] and second[1] and first[1] != second[1])
            separate_feeds += bool(first[2] and second[2] and first[2] != second[2])
            single += len(refs) == 1
        if title:
            cited.add(title)
            grounded += 1
            if speaker:
                citing.add(speaker)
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
        "visible_with_stored_text_quote": article_quotes,
        "followups_after_panel": replies,
        "distinct_visible_agent_ids": len(speakers),
        "distinct_visible_models": len(models),
        "completed_different_opening_models": separate_models,
        "completed_different_opening_headlines": separate_titles,
        "completed_different_opening_feed_labels": separate_feeds,
        "completed_single_headline_packets": single,
        "visible_floors_with_traceable_quote": grounded,
        "distinct_cited_headlines": len(cited),
        "distinct_agents_with_traceable_quote": len(citing),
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
