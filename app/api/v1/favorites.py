"""User favorite/watchlist API routes."""


from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_current_user, get_favorite_service
from app.schemas.favorite import (
    FavoriteListResponse,
    FavoriteStatusResponse,
    FavoriteToggleResponse,
)
from app.services.favorite_service import FavoriteService
from app.services.user_activity import record

router = APIRouter()


@router.get("", response_model=FavoriteListResponse)
def list_favorites(
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    service: FavoriteService = Depends(get_favorite_service),
    user=Depends(get_current_user),
):
    """Get current user's favorite ETFs."""
    return service.list_favorites(username=service.owner_name(user.id), limit=limit)


@router.get("/selected")
def selected_favorites(
    codes: str = Query(min_length=1, max_length=4200),
    service: FavoriteService = Depends(get_favorite_service),
    user=Depends(get_current_user),
) -> list[str]:
    """Return only the requested codes in the current user's watchlist."""
    return service.selected_codes(service.owner_name(user.id), codes.split(",")[:200])


@router.get("/{etf_code}/status", response_model=FavoriteStatusResponse)
def check_favorite(
    etf_code: str,
    service: FavoriteService = Depends(get_favorite_service),
    user=Depends(get_current_user),
):
    """Check if an ETF is in user's favorites."""
    is_fav = service.is_favorite(username=service.owner_name(user.id), etf_code=etf_code)
    return FavoriteStatusResponse(etf_code=etf_code, is_favorite=is_fav)


@router.post("/{etf_code}/toggle", response_model=FavoriteToggleResponse)
def toggle_favorite(
    etf_code: str,
    service: FavoriteService = Depends(get_favorite_service),
    user=Depends(get_current_user),
):
    """Toggle favorite status for an ETF."""
    added = service.toggle_favorite(username=service.owner_name(user.id), etf_code=etf_code)
    record(service.db, user.id, "favorite_add" if added else "favorite_remove", "工作台")
    return FavoriteToggleResponse(
        etf_code=etf_code,
        is_favorite=added,
        message="已添加收藏" if added else "已取消收藏",
    )


@router.post("/{etf_code}/add", response_model=FavoriteToggleResponse)
def add_favorite(
    etf_code: str,
    service: FavoriteService = Depends(get_favorite_service),
    user=Depends(get_current_user),
):
    """Add an ETF to favorites."""
    added = service.add_favorite(username=service.owner_name(user.id), etf_code=etf_code)
    if added:
        record(service.db, user.id, "favorite_add", "工作台")
    return FavoriteToggleResponse(
        etf_code=etf_code,
        is_favorite=added,
        message="已添加收藏" if added else "已在收藏中",
    )


@router.delete("/{etf_code}", response_model=FavoriteToggleResponse)
def remove_favorite(
    etf_code: str,
    service: FavoriteService = Depends(get_favorite_service),
    user=Depends(get_current_user),
):
    """Remove an ETF from favorites."""
    removed = service.remove_favorite(username=service.owner_name(user.id), etf_code=etf_code)
    if removed:
        record(service.db, user.id, "favorite_remove", "工作台")
    return FavoriteToggleResponse(
        etf_code=etf_code,
        is_favorite=not removed,
        message="已取消收藏" if removed else "未在收藏中",
    )
