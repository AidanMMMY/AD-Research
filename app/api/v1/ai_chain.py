"""Read-only industry-chain view. All inputs are shared market data."""

from threading import Lock
from time import monotonic
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.services.news.ai_chain import industry_chain

router = APIRouter(dependencies=[Depends(get_current_user)])

# Coalesce concurrent reads of the same large window. No sessions, user data or
# credentials enter this two-slot cache. The response carries its actual cutoff.
_locks = {"24h": Lock(), "7d": Lock()}
_latest: dict[str, tuple[object, float, dict]] = {}


@router.get("")
def read_chain(
    response: Response,
    window: Literal["24h", "7d"] = "24h",
    db: Session = Depends(get_db),
) -> dict:
    response.headers["Cache-Control"] = "private, no-store"
    with _locks[window]:
        cached = _latest.get(window)
        if cached and cached[0] is db.get_bind() and cached[1] > monotonic():
            return cached[2]
        result = industry_chain(db, window)
        _latest[window] = (db.get_bind(), monotonic() + 60, result)
        return result


@router.get("/transmission")
def read_transmission(
    baseline: Literal["2026-11-07", "2026-12-05"],
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict:
    from app.services.news.compute_updates import compute_updates

    if len(request.query_params.getlist("baseline")) != 1:
        raise HTTPException(422, "请指定唯一基准日")
    response.headers["Cache-Control"] = "private, no-store"
    return compute_updates(db, baseline)
