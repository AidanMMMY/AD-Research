"""Cryptocurrency API routes.

Provides endpoints for listing, detail, price history, indicators,
scores, signals, research, and backtest data specifically for
cryptocurrency instruments (market="CRYPTO").

Reuses the existing ETFService, IndicatorService, ScoringService,
SignalService, MarketDataService, and ResearchService so that no
dedicated crypto service is needed — all downstream systems are
already instrument-agnostic.
"""

import math
from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import (
    get_current_user,
    get_db,
    get_etf_service,
    get_indicator_service,
    get_market_data_service,
    get_scoring_service,
    get_signal_service,
)
from app.data.crypto_quality import LAST_SPOT_DAY, retired
from app.data.providers.binance_provider import BinanceProvider
from app.schemas.crypto import (
    CryptoDetailOut,
    CryptoInfoOut,
    CryptoListResponse,
    DailyBarOut,
    IndicatorHistoryOut,
    IndicatorOut,
)
from app.schemas.etf import ETFFilterParams, ETFInfoResponse
from app.services.etf_service import ETFService
from app.services.indicator_service import IndicatorService
from app.services.market_data_service import MarketDataService
from app.services.research_service import ResearchService
from app.services.scoring_service import ScoringService
from app.services.signal_service import SignalService

router = APIRouter(dependencies=[Depends(get_current_user)])


# ---------------------------------------------------------------------------
# Helper – enrich ETFInfoResponse with live price from Binance
# ---------------------------------------------------------------------------


def _quotes(codes: list[str]) -> dict:
    if not codes:
        return {}
    try:
        df = BinanceProvider().fetch_realtime_quotes(codes)
    except Exception:
        return {}
    quotes = {}
    for _, row in df.iterrows():
        code = row.get("etf_code")
        if code not in codes or retired(code, datetime.now(UTC).date()):
            continue
        values = {
            k: float(row[k])
            for k in ("price", "price_change_pct", "high", "low", "volume", "amount")
            if row.get(k) is not None and math.isfinite(row[k])
        }
        if values.get("price", 0) <= 0:
            continue
        try:
            stamp = datetime.fromtimestamp(row.get("observed_ms") / 1000, UTC)
            if stamp <= datetime.now(UTC) + timedelta(minutes=1):
                values["last_updated"] = stamp
        except (OSError, TypeError, ValueError, OverflowError):
            pass
        quotes[code] = values
    return quotes


def _enrich_with_realtime(items: list[ETFInfoResponse]) -> list[CryptoInfoOut]:
    quotes = _quotes([i.code for i in items if i.market == "CRYPTO"])
    enriched: list[CryptoInfoOut] = []
    for item in items:
        q = quotes.get(item.code, {}) if quotes else {}
        change_pct = q.get("price_change_pct")
        enriched.append(
            CryptoInfoOut(
                code=item.code,
                name=item.name,
                name_zh=item.name_zh,
                exchange=item.exchange,
                market=item.market,
                category=item.category,
                currency=item.currency,
                instrument_type=item.instrument_type,
                status=item.status,
                price=q.get("price"),
                change_24h=change_pct,  # deprecated alias for change_pct
                change_pct=change_pct,
                volume_24h=q.get("volume"),
                last_updated=q.get("last_updated"),
                spot_last_day=LAST_SPOT_DAY.get(item.code),
            )
        )
    return enriched


# ---------------------------------------------------------------------------
# Instrument list & detail
# ---------------------------------------------------------------------------


@router.get("", response_model=CryptoListResponse)
def list_crypto(
    market: str = Query("CRYPTO"),
    exchange: str = Query(None),
    category: str = Query(None),
    search: str = Query(None),
    sort_by: str = Query("name"),
    sort_order: str = Query("asc"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    service: ETFService = Depends(get_etf_service),
):
    """List cryptocurrency instruments with optional filtering.

    Enriched with live 24hr price data from Binance when available.
    """
    params = ETFFilterParams(
        market=market,
        category=category,
        search=search,
        page=page,
        page_size=page_size,
    )
    response = service.list_etfs(params)
    return CryptoListResponse(
        items=_enrich_with_realtime(response.items),
        total=response.total,
        page=response.page,
        page_size=response.page_size,
    )


@router.get("/{code}", response_model=CryptoDetailOut)
def get_crypto(
    code: str,
    service: ETFService = Depends(get_etf_service),
    indicator_service: IndicatorService = Depends(get_indicator_service),
):
    """Full detail for a single cryptocurrency instrument.

    Includes basic info, live price, and latest technical indicators.
    """
    etf = service.get_etf(code)
    if not etf or etf.market != "CRYPTO":
        raise HTTPException(status_code=404, detail=f"Instrument {code} not found")

    quote = _quotes([etf.code]).get(etf.code, {})
    change_24h = quote.get("price_change_pct")

    # Latest indicator
    latest_indicator = None
    try:
        ind = indicator_service.get_latest(code)
        if ind:
            latest_indicator = IndicatorOut.model_validate(ind)
    except Exception:
        pass

    return CryptoDetailOut(
        code=etf.code,
        name=etf.name,
        name_zh=etf.name_zh,
        exchange=etf.exchange,
        market=etf.market,
        category=etf.category,
        currency=etf.currency,
        instrument_type=etf.instrument_type,
        status=etf.status,
        price=quote.get("price"),
        last_updated=quote.get("last_updated"),
        spot_last_day=LAST_SPOT_DAY.get(etf.code),
        change_24h=change_24h,  # deprecated alias for change_pct
        change_pct=change_24h,
        high_24h=quote.get("high"),
        low_24h=quote.get("low"),
        volume_24h=quote.get("volume"),
        amount_24h=quote.get("amount"),
        latest_indicator=latest_indicator,
    )


# ---------------------------------------------------------------------------
# Price history (OHLCV)
# ---------------------------------------------------------------------------


@router.get("/{code}/history", response_model=list[DailyBarOut])
def get_crypto_history(
    code: str,
    start_date: date = Query(None),
    end_date: date = Query(None),
    limit: int = Query(365, ge=1, le=2000),
    db: Session = Depends(get_db),
    service: MarketDataService = Depends(get_market_data_service),
):
    """Historical daily OHLCV bars for a cryptocurrency.

    Falls back to Binance provider when no local data exists yet.
    """
    history = service.get_history(code, start=start_date, end=end_date, limit=limit)
    if history and (history.items or history.excluded_prices or history.spot_last_day):
        return [DailyBarOut.model_validate(b) for b in history.items]

    # Fallback: fetch from Binance directly
    try:
        provider = BinanceProvider()
        e = min(end_date or date.max, datetime.now(UTC).date() - timedelta(days=1))
        s = start_date or e - timedelta(days=limit - 1)
        if s > e:
            return []
        df = provider.fetch_daily_bars([code], s, e)
        if df.empty:
            return []
        df = df.sort_values("trade_date").tail(limit)
        return [
            DailyBarOut(
                trade_date=row["trade_date"],
                open=row.get("open"),
                high=row.get("high"),
                low=row.get("low"),
                close=row.get("close"),
                volume=row.get("volume"),
                amount=row.get("amount"),
                change_pct=row["change_pct"] if math.isfinite(row["change_pct"]) else None,
            )
            for _, row in df.iterrows()
        ]
    except Exception:
        return []


# ---------------------------------------------------------------------------
# Indicators
# ---------------------------------------------------------------------------


@router.get("/{code}/indicators", response_model=IndicatorOut)
def get_crypto_indicators(
    code: str,
    service: IndicatorService = Depends(get_indicator_service),
):
    """Latest technical indicators for a cryptocurrency."""
    result = service.get_latest(code)
    if not result:
        raise HTTPException(
            status_code=404, detail=f"No indicators found for {code}"
        )
    return IndicatorOut.model_validate(result)


@router.get("/{code}/indicators/history", response_model=IndicatorHistoryOut)
def get_crypto_indicator_history(
    code: str,
    start_date: date = Query(None, alias="start"),
    end_date: date = Query(None, alias="end"),
    limit: int = Query(365, ge=1, le=2000),
    service: IndicatorService = Depends(get_indicator_service),
):
    """Historical technical indicators for a cryptocurrency."""
    items = service.get_history(
        code, start=start_date, end=end_date, limit=limit
    )
    return IndicatorHistoryOut(
        items=[IndicatorOut.model_validate(i) for i in items],
        count=len(items),
    )


# ---------------------------------------------------------------------------
# Score
# ---------------------------------------------------------------------------


@router.get("/{code}/score")
def get_crypto_score(
    code: str,
    service: ScoringService = Depends(get_scoring_service),
):
    """Latest composite score for a cryptocurrency."""
    result = service.get_latest_score(code)
    if not result:
        raise HTTPException(
            status_code=404, detail=f"No score found for {code}"
        )
    return result


# ---------------------------------------------------------------------------
# Signals
# ---------------------------------------------------------------------------


@router.get("/{code}/signals")
def get_crypto_signals(
    code: str,
    limit: int = Query(20, ge=1, le=200),
    service: SignalService = Depends(get_signal_service),
    current_user=Depends(get_current_user),
):
    """Recent trading signals for a cryptocurrency."""
    return service.get_signals(etf_code=code, limit=limit, user_id=current_user.id)


# ---------------------------------------------------------------------------
# Research / AI note
# ---------------------------------------------------------------------------


@router.get("/{code}/research")
def get_crypto_research(
    code: str,
    limit: int = Query(5, ge=1, le=50),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Recent AI-generated research notes for a cryptocurrency."""
    service = ResearchService(db)
    notes = service.get_notes(instrument_code=code, limit=limit, user_id=current_user.id)
    return [
        {
            "id": n.id,
            "note_type": n.note_type,
            "summary": n.summary,
            "content": n.content,
            "sentiment": n.sentiment,
            "confidence": n.confidence,
            "generated_at": n.generated_at.isoformat() if n.generated_at else None,
        }
        for n in notes
    ]


# ---------------------------------------------------------------------------
# Market list
# ---------------------------------------------------------------------------


@router.get("/markets/list")
def list_crypto_markets(service: ETFService = Depends(get_etf_service)):
    """List distinct market labels available for crypto (always ["CRYPTO"])."""
    return {"markets": ["CRYPTO"]}
