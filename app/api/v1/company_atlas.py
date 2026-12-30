"""Public market evidence inside the existing authenticated instrument workspace."""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.models.etf import ETFInfo
from app.services.atlas_depth import depth
from app.services.atlas_profiles import eligible, profile
from app.services.atlas_signals import signals

router = APIRouter(dependencies=[Depends(get_current_user)])


@router.get("/{code}")
def read_atlas(code: str, response: Response, db: Session = Depends(get_db)) -> dict:
    response.headers["Cache-Control"] = "private, no-store"
    item = db.get(ETFInfo, code) if len(code) <= 20 else None
    if (
        not item
        or item.status != "active"
        or item.instrument_type != "STOCK"
        or not eligible(code, item.market)
    ):
        raise HTTPException(status_code=404, detail="该标的不在公司百科范围内")
    cn = item.market == "A股"
    business = profile(code, item.name)
    filings = depth(db, code)
    # An uncommon ticker or a busy symbol must not stall the whole company page.
    leads = []
    state = "ok"
    try:
        with db.begin_nested():
            if db.get_bind().dialect.name == "postgresql":
                db.execute(text("SET LOCAL statement_timeout='2200ms'"))
            leads = signals(db, code, item.name)
    except OperationalError as error:
        if getattr(error.orig, "pgcode", None) != "57014":
            raise
        state = "timeout"
    return {
        "code": code,
        "name": item.name,
        "market": item.market,
        "status": item.status,
        "industry": (item.category if cn and item.category not in ("股票", "A股", "个股") else None)
        or item.industry,
        "sector": ("申万一级 · " + item.sw_l1 if cn and item.sw_l1 else item.sector),
        "listed": item.list_date,
        "business": business,
        "depth": filings,
        "signals": leads,
        "signals_status": state,
        "as_of": datetime.now(UTC),
    }
