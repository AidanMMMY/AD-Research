"""Authenticated archive. Page reads never publish or trigger external work."""

from datetime import UTC, date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.models.discovery_edition import DiscoveryEdition as Issue
from app.services.discovery_editions import previous_week

router = APIRouter(dependencies=[Depends(get_current_user)])


@router.get("")
def read_edition(
    response: Response,
    market: Literal["A股", "US"] = "A股",
    week: date | None = None,
    db: Session = Depends(get_db),
):
    response.headers["Cache-Control"] = "private, no-store"
    weeks = list(
        db.scalars(select(Issue.week).filter_by(market=market).order_by(Issue.week.desc()))
    )
    active = week or (weeks[0] if weeks else None)
    row = db.get(Issue, (market, active)) if active in weeks else None
    return {
        "market": market,
        "weeks": weeks,
        "expected": previous_week(datetime.now(UTC)),
        "edition": (
            {
                "week": row.week,
                "published_at": (
                    row.published_at.astimezone(UTC)
                    if row.published_at.tzinfo
                    else row.published_at.replace(tzinfo=UTC)
                ),
                **row.content,
            }
            if row
            else None
        ),
    }


def _notebook(issue):
    if not issue:
        return None
    fallback = None
    for desk in issue.payload.get("desks", {}).values():
        if not desk.get("name") or not desk.get("question"):
            continue
        item = {"cutoff": issue.cutoff, "name": desk["name"], "question": desk["question"]}
        quote = (desk.get("quote") or "").strip()
        if desk.get("state") == "pass" and len(quote) >= 4 and (desk.get("finding") or "").strip():
            ref = next((r for r in desk.get("items", []) if quote in r["title"]), None)
            if ref:
                return {
                    **item,
                    "finding": desk["finding"],
                    "evidence": ref["title"],
                    "id": ref["id"],
                }
        if not fallback and desk.get("items"):
            fallback = item
    return fallback


@router.get("/preview")
def preview(response: Response, db: Session = Depends(get_db)):
    """Fixed-size projections of saved, member-visible issues. No on-demand generation."""
    from sqlalchemy import func

    from app.models.digest import OpportunityEdition
    from app.services.digest.radar import SHANGHAI, latest_cutoff

    response.headers["Cache-Control"] = "private, no-store"
    now = datetime.now(UTC)
    expected = previous_week(now)
    latest = (
        select(Issue.market, func.max(Issue.week).label("week"))
        .where(Issue.week <= expected, Issue.market.in_(["A股", "US"]))
        .group_by(Issue.market)
        .subquery()
    )
    issues = db.scalars(
        select(Issue).join(
            latest, (Issue.market == latest.c.market) & (Issue.week == latest.c.week)
        )
    )
    markets = {}
    for row in issues:
        content = row.content
        dates = content.get("dates") or []
        lead = next((s for s in content.get("stories", []) if s.get("id") == "steady"), None)
        pick = None
        if not content.get("reason") and lead and lead.get("items") and len(dates) == 64:
            first = lead["items"][0]
            if len(first.get("window", [])) == 64:
                pick = {k: first[k] for k in ("name", "code", "quarter", "window", "volatility")}
                pick["without_best"] = first.get("without_best")
        markets[row.market] = {
            "week": row.week,
            "as_of": dates[-1] if dates else None,
            "eligible": content.get("eligible"),
            "universe": content.get("universe"),
            "reason": content.get("reason"),
            "pick": pick,
        }
    issue = db.scalar(
        select(OpportunityEdition)
        .where(
            OpportunityEdition.period == "field",
            OpportunityEdition.cutoff <= latest_cutoff(now.astimezone(SHANGHAI)),
        )
        .order_by(OpportunityEdition.cutoff.desc())
        .limit(1)
    )
    return {"expected": expected, "markets": markets, "notebook": _notebook(issue)}
