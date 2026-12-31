from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.services.metal_observations import evidence

router = APIRouter(dependencies=[Depends(get_current_user)])


@router.get("/evidence/{code}")
def metal_evidence(code: Literal["AL0", "CU0"], trade_date: date, db: Session = Depends(get_db)):
    return evidence(db, code, trade_date)
