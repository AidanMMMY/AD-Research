"""Public market evidence inside the existing authenticated instrument workspace."""

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.models.etf import ETFInfo
from app.services.atlas_evolution import disclosures
from app.services.atlas_profiles import eligible, profile
from app.services.atlas_signals import signals

router = APIRouter(dependencies=[Depends(get_current_user)])


@router.get("/{code}")
def read_atlas(
    code: str, response: Response, db: Session = Depends(get_db), timeline_at: date | None = None
) -> dict:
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
    now = datetime.now(UTC)
    local = now.astimezone(ZoneInfo("Asia/Shanghai"))
    if timeline_at and not date(1990, 1, 1) <= timeline_at <= local.date():
        raise HTTPException(status_code=422, detail="请选择北京时间今天或更早的日期")
    cutoff = (
        min(local, datetime.combine(timeline_at, time.max, local.tzinfo)) if timeline_at else local
    )
    filings, timeline = disclosures(db, code, cutoff, historical=timeline_at is not None)
    if timeline_at:
        # Never combine current leads, classifications or verified facts with a past view.
        return {
            "code": code,
            "as_of": now,
            "timeline": timeline,
            "depth": [],
            "signals": [],
            "business": None,
            "industry": None,
            "sector": None,
            "listed": None,
        }
    business = profile(code, item.name)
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
        "timeline": timeline,
        "as_of": now,
    }
