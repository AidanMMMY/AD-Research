"""Account-scoped product update preferences. No send endpoint."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, StrictBool
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.services.product_updates import set_subscription, subscribed

router = APIRouter()


class Preference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


@router.get("/preferences", response_model=Preference)
def get_preferences(user=Depends(get_current_user), db: Session = Depends(get_db)):
    return Preference(enabled=subscribed(db, user.id))


@router.put("/preferences", response_model=Preference)
def update_preferences(
    data: Preference, user=Depends(get_current_user), db: Session = Depends(get_db)
):
    set_subscription(db, user.id, data.enabled)
    return data
