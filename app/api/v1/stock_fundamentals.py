from datetime import date

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_current_user, get_stock_fundamental_service
from app.schemas.stock_fundamental import DailyValuations, StockFundamentalResponse
from app.services.stock_fundamental_service import StockFundamentalService

router = APIRouter(dependencies=[Depends(get_current_user)])


@router.get("/{code}", response_model=StockFundamentalResponse)
def get_stock_fundamental(
    code: str,
    service: StockFundamentalService = Depends(get_stock_fundamental_service),
):
    """Get latest valuation and income data for an A-share stock.

    Returns PE(TTM), PB, market cap (CNY 万元), turnover rate,
    volume ratio, EPS, ROE, revenue YoY growth, and margin data.
    """
    result = service.get_latest(code)
    if result is None:
        raise HTTPException(status_code=404, detail=f"Fundamental data not found for {code}")
    return result


@router.get("/{code}/history", response_model=DailyValuations)
def get_daily_valuations(
    code: str,
    start_date: date,
    end_date: date,
    service: StockFundamentalService = Depends(get_stock_fundamental_service),
):
    """Observed valuation dates only. No latest statements or forward-fills."""
    if not 0 <= (end_date - start_date).days < 366:
        raise HTTPException(status_code=422, detail="请选择不超过 366 天的有效区间")
    return {"items": service.history(code, start_date, end_date)}
