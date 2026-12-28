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
