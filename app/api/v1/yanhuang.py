"""The public catalogue stays in the SPA. Private copies require an enabled personal session."""

import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_current_user
from app.schemas.auth import UserResponse
from app.services import yanhuang as reader

router = APIRouter()
PRIVATE = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
User = Annotated[UserResponse, Depends(get_current_user)]
Issue = Annotated[str, Path(pattern=r"^[0-9]{4}-[0-9]{2}$")]
Number = Annotated[int, Path(ge=1, le=999)]


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=2, max_length=80)
    year: int | None = Field(default=None, ge=1991, le=2016)
    offset: int = Field(default=0, ge=0, le=100000)


def _call(func, *args):
    try:
        return func(*args)
    except (reader.Unavailable, sqlite3.Error) as exc:
        raise HTTPException(503, "原刊库暂不可用，请稍后重试", headers=PRIVATE) from exc
    except LookupError as exc:
        raise HTTPException(404, "未收录该页", headers=PRIVATE) from exc


def _folder(user, revision):
    folder = _call(reader.shelf, user.id)
    if folder is None:
        raise HTTPException(403, "无权访问此私藏", headers=PRIVATE)
    if folder.name != revision:
        raise HTTPException(409, "馆藏版本已更新，请刷新", headers=PRIVATE)
    return folder


@router.get("/catalog")
def available(response: Response, user: User):
    response.headers.update(PRIVATE)
    folder = _call(reader.shelf, user.id)
    return _call(reader.catalog, folder) if folder else {"issues": [], "revision": None}


@router.post("/{revision}/search")
def search(revision: str, body: Query, response: Response, user: User):
    response.headers.update(PRIVATE)
    folder = _folder(user, revision)
    if not 2 <= len(reader.normalize(body.text)) <= 80:
        raise HTTPException(422, "请输入 2 至 80 个有效字符", headers=PRIVATE)
    return _call(reader.search, folder, body.text, body.year, body.offset)


@router.get("/{revision}/reprint/{key}")
def reprint(revision: str, key: Issue, response: Response, user: User):
    response.headers.update(PRIVATE)
    return _call(reader.reprint, _folder(user, revision), key)


@router.get("/{revision}/{issue}/{n}")
def read(revision: str, issue: Issue, n: Number, response: Response, user: User):
    response.headers.update(PRIVATE)
    data = _call(reader.page, _folder(user, revision), issue, n)
    if data is None:
        raise HTTPException(404, "未收录该页", headers=PRIVATE)
    return data


@router.get("/{revision}/{issue}/{n}/image")
def image(revision: str, issue: Issue, n: Number, user: User):
    data = _call(reader.render, _folder(user, revision), issue, n)
    return Response(data, media_type="image/jpeg", headers=PRIVATE)
