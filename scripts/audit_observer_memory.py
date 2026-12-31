"""Read-only public notebook memory and radar revisions, with no generated text in output."""

import argparse
import json
from collections import Counter
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text

from app.core.database import SessionLocal
from app.models.digest import OpportunityEdition
from app.services.digest.radar import SHANGHAI, WEEK, _label
from app.services.digest.specialists import DOMAINS
from app.services.news.world_feeds import LINK_ONLY_SOURCES

PERIODS = ("field", "week", "week_v2", "month", "quarter")
DESK_STATES = {"pass", "unchanged", "empty", "pending", "unknown", "conflict", "unanchored"}
REVIEWS = {"passed", "pending", "held", "off", "restricted", "insufficient"}


def _valid(value):
    return isinstance(value, str) and bool(value.strip())


def _items(desk, cutoff):
    # "previous" is model context, not an independently verified historical record.
    items = {}
    for item in desk.get("items") or []:
        try:
            stamp = datetime.fromisoformat(item["date"])
            key = item["id"]
            if (
                type(key) is not int
                or key <= 0
                or key in items
                or not stamp.tzinfo
                or not cutoff - WEEK <= stamp.astimezone(SHANGHAI).date() < cutoff
                or not _valid(item["source"])
                or item["source"] in LINK_ONLY_SOURCES
                or not _valid(item["title"])
                or not _label(item["title"])
            ):
                return None
            items[key] = item["title"]
        except (ValueError, KeyError, TypeError):
            return None
    return items


def _observe(desk, cutoff, prior):
    state = desk.get("state")
    if not isinstance(state, str) or state not in DESK_STATES:
        state = "unavailable"
    items = _items(desk, cutoff)
    if items is None or (not items and state in {"pass", "unchanged"}):
        state = "unavailable"
    quote, finding = desk.get("quote"), desk.get("finding")
    if state == "pass" and (
        not _valid(finding)
        or not _valid(quote)
        or len(quote.strip()) < 4
        or not any(quote in title for title in items.values())
    ):
        state = "unanchored"
    record = {"cutoff": str(cutoff), "state": state}
    if state not in {"pass", "unchanged"}:
        if prior:
            record["last_verified"] = prior["last"]
        return record, None
    seen = prior["seen"].copy() if prior else set()
    titles = prior["titles"].copy() if prior else set()
    labels = {_label(t) for i, t in items.items() if i not in seen}
    new = labels - titles
    if prior:
        record.update(first=prior["first"], baseline=prior["last"], new_title_candidates=len(new))
    if state == "unchanged":
        # An unchanged row with no prior approved baseline is not an opinion.
        if not prior or new or {_label(t) for t in items.values()} != prior["recent"]:
            return dict(record, trajectory="unverified_carry"), None
        record["trajectory"] = "same_titles"
        return record, {**prior, "day": cutoff, "seen": seen | items.keys()}
    if not prior:
        record.update(first=str(cutoff), trajectory="first_observed")
    else:
        record["trajectory"] = "same_wording" if finding == prior["finding"] else "wording_changed"
    anchors = [i for i, title in items.items() if quote in title]
    if len(anchors) == 1:
        record["source_article_id"] = anchors[0]
    recent = {_label(t) for t in items.values()}
    return record, {
        "first": record["first"],
        "last": str(cutoff),
        "day": cutoff,
        "finding": finding,
        "seen": seen | items.keys(),
        "titles": titles | recent,
        "recent": recent,
    }


def _radar(row):
    payload = row.payload
    review = payload.get("review") or {}
    status = review.get("status")
    # Archive, review, and delivery are separate. Never infer a release from a saved issue.
    return {
        "edition": row.period,
        "cutoff": str(row.cutoff),
        "archive": bool(payload.get("archive")),
        "verdict": status if status in REVIEWS else "unavailable",
        "topics": len(payload.get("topics") or []),
        "lookback_questions": len(payload.get("lookback") or []),
        "release": "not_cleared"
        if payload.get("archive") or status != "passed"
        else "not_verified",
    }


def audit(db, as_of):
    if as_of.tzinfo is None:
        raise ValueError("timezone_required")
    cutoff = as_of.astimezone(SHANGHAI).date()
    rows = db.scalars(
        select(OpportunityEdition)
        .where(
            OpportunityEdition.period.in_(PERIODS),
            OpportunityEdition.created_at <= as_of.astimezone(UTC),
            OpportunityEdition.cutoff.between(cutoff - timedelta(days=365), cutoff),
        )
        .order_by(OpportunityEdition.cutoff, OpportunityEdition.period)
    )
    history, memory, radar, issues = {}, {}, [], []
    for row in rows:
        if row.period != "field":
            radar.append(_radar(row))
            continue
        p = row.payload
        if p.get("cutoff") != str(row.cutoff) or row.cutoff.weekday() != 6:
            issues.append({"cutoff": str(row.cutoff), "state": "invalid_cutoff"})
            continue
        counts = Counter()
        for key, desk in (p.get("desks") or {}).items():
            if key not in DOMAINS:
                counts["unknown_desk"] += 1
                continue
            if not isinstance(desk, dict):
                desk = {}
            identity = (desk.get("question"), desk.get("risk"))
            prior = memory.pop(key, None)
            gap = None
            if prior and prior["day"] != row.cutoff - WEEK:
                gap = "missing_period"
            elif prior and prior["identity"] != identity:
                gap = "scope_changed"
            if gap:
                prior = None
            if not all(_valid(s) for s in identity):
                desk = {}
            event, fresh = _observe(desk, row.cutoff, prior)
            if gap:
                event["break"] = gap
            if fresh:
                memory[key] = {**fresh, "identity": identity}
            history.setdefault(key, []).append(event)
            counts[event["state"]] += 1
        issues.append(
            {
                "cutoff": str(row.cutoff),
                "states": dict(counts),
                "truncated": p.get("truncated") if isinstance(p.get("truncated"), bool) else None,
                "overall_review_recorded": bool(p.get("review")),
            }
        )
    return {"as_of": as_of.isoformat(), "issues": issues, "desks": history, "radar": radar}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", type=datetime.fromisoformat, default=datetime.now(UTC))
    args = parser.parse_args()
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout='4s'"))
        with db.no_autoflush:
            print(json.dumps(audit(db, args.as_of)))
