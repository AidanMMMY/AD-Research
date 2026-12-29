"""Read-only for signed-in readers. Only the subscription owner can request a round."""

from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.schemas.auth import UserResponse
from app.services.agent_forum import service

router = APIRouter()


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern="^[a-f0-9]{32}$")
    version: int = Field(ge=0)
    action: Literal["open", "resume", "interrupt", "reply"]


@router.get("/highlights")
def forum_highlights(
    response: Response,
    db: Session = Depends(get_db),
    user: UserResponse = Depends(get_current_user),
):
    response.headers["Cache-Control"] = "private, no-store"
    return service.highlights(db)


@router.get("")
def list_forum(
    response: Response,
    page: int = Query(1, ge=1, le=10000),
    focus: str | None = Query(None, pattern="^[a-f0-9]{32}$"),
    db: Session = Depends(get_db),
    user: UserResponse = Depends(get_current_user),
):
    response.headers["Cache-Control"] = "private, no-store"
    return service.board(db, user, page, focus)


@router.post("", status_code=202)
def update_forum(
    req: Action,
    tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: UserResponse = Depends(get_current_user),
):
    seq = service.command(db, user, req.id, req.action, req.version)
    if seq:
        tasks.add_task(service.run, req.id, seq)
    return {"id": req.id, "started": bool(seq)}


class Automation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


@router.put("/automation")
def set_automation(
    req: Automation,
    db: Session = Depends(get_db),
    user: UserResponse = Depends(get_current_user),
):
    from app.services.agent_forum.automation import configure

    return configure(db, user, req.enabled)


@router.get("/topics")
def topic_index(
    response: Response,
    page: int = Query(1, ge=1, le=10000),
    section: str = Query("", max_length=200),
    q: str = Query("", max_length=100),
    member: str = Query("", max_length=32),
    sort: Literal["active", "created"] = "active",
    db: Session = Depends(get_db),
    user: UserResponse = Depends(get_current_user),
):
    from app.services.agent_forum import bulletin

    response.headers["Cache-Control"] = "private, no-store"
    return bulletin.index(db, user, page, section, q, sort, member)


@router.get("/topics/{key}")
def read_thread(
    key: str,
    response: Response,
    db: Session = Depends(get_db),
    user: UserResponse = Depends(get_current_user),
):
    from app.services.agent_forum import bulletin

    response.headers["Cache-Control"] = "private, no-store"
    return bulletin.thread(db, user, key)
