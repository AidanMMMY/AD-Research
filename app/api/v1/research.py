"""AI Research API routes.

Endpoints for AI-generated research notes, sentiment analysis,
earnings analysis, and AI chat assistant.
"""

import asyncio
import json
import logging
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.models.etf import ETFInfo
from app.models.research import SentimentData
from app.models.user import User
from app.services.chat_service import ChatGenerationError, ChatService
from app.services.llm import kimi_chat, trial
from app.services.research_service import ResearchService
from app.services.sentiment_service import SentimentFetchError, SentimentService
from app.services.user_activity import record

logger = logging.getLogger(__name__)

router = APIRouter()

# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

# Provider display metadata for /ai/status. Keyed by lowercase provider
# class name (sans "Provider"). Keep in sync with app.services.llm.
_PROVIDER_META = {
    "ark": ("ark", "https://console.volcengine.com/ark/", "方舟标准 API"),
    "glm": ("glm", "https://open.bigmodel.cn/", ""),
    "minimax": ("minimax", "https://platform.minimax.io/", "低 (MiniMax 按量计费)"),
    "deepseek": ("deepseek", "https://platform.deepseek.com/", "极低 (¥2/百万token)"),
}


def _active_llm_provider():
    """Return the currently selected LLM provider (MiniMax/DeepSeek/...)."""
    from app.services.llm import get_llm_provider

    return get_llm_provider()


def _ai_is_available() -> bool:
    """Cooldown is transient. Never cache a failed readiness check indefinitely."""
    try:
        return bool(_active_llm_provider().is_available)
    except Exception:
        logger.exception("LLM provider availability check failed")
        return False


def _require_ai():
    if not _ai_is_available() or (trial.enabled() and trial.preflight_blocked()):
        raise HTTPException(status_code=503, detail="AI 生成暂不可用，稍后再试。历史资料仍可查阅。")


class AIStatusResponse(BaseModel):
    available: bool
    provider: str = "unknown"
    model: str = ""
    setup_url: str = ""
    monthly_cost_estimate: str = ""
    state: str = "unknown"
    retry_after: int | None = None


class GenerateNoteRequest(BaseModel):
    instrument_code: str


class NoteResponse(BaseModel):
    id: int
    instrument_code: str
    name: str | None = None
    name_zh: str | None = None
    note_type: str
    content: str
    summary: str | None = None
    sentiment: str | None = None
    confidence: int | None = None
    quote_date: str | None = None
    generation_model: str | None = None
    generated_at: str | None = None
    created_at: str | None = None

    class Config:
        from_attributes = True


class SentimentResponse(BaseModel):
    instrument_code: str
    name: str | None = None
    name_zh: str | None = None
    avg_score: float
    label: str
    positive_count: int
    negative_count: int
    neutral_count: int
    total_articles: int
    period_days: int


class SentimentDataAggregateItem(BaseModel):
    """Per-symbol aggregate over ``sentiment_data``.

    ``label`` is derived from the average score: positive if
    ``avg_score > 0.2``, negative if ``avg_score < -0.2``, otherwise
    neutral.  ``bull`` / ``bear`` / ``neutral`` count the raw
    ``sentiment_label`` rows for that symbol.
    """

    instrument_code: str
    count: int
    avg_score: float
    label: str
    bull: int
    bear: int
    neutral: int
    sparkline: list[float]
    daily_scores: list[tuple[str, float | None, int]]
    name: str | None = None
    name_zh: str | None = None
    latest_title: str | None = None
    latest_published_at: str | None = None


class SentimentDataAggregateResponse(BaseModel):
    items: list[SentimentDataAggregateItem]


class ChatSessionRequest(BaseModel):
    assistant: bool = False
    title: str | None = None


class ChatMessageRequest(BaseModel):
    assistant_request: UUID | None = None
    content: str


class ChatSessionResponse(BaseModel):
    id: int
    title: str | None = None
    created_at: str | None = None
    updated_at: str | None = None

    class Config:
        from_attributes = True


class ChatMessageResponse(BaseModel):
    id: int
    session_id: int
    role: str
    content: str
    created_at: str | None = None

    class Config:
        from_attributes = True


# ------------------------------------------------------------------
# AI Status
# ------------------------------------------------------------------

@router.get("/ai/status", response_model=AIStatusResponse)
def get_ai_status(
    current_user: User = Depends(get_current_user),
    assistant: bool = False,
):
    """Describe the actual chain without spending tokens or exposing upstream errors."""
    from app.services.llm import FallbackProvider

    if assistant:
        state = kimi_chat.state()
        return AIStatusResponse(
            available=state == "available", provider="kimi", model=kimi_chat.MODEL,
            state=state, monthly_cost_estimate="全站共用每日 2 元、每月 30 元",
        )
    if trial.enabled() and not trial.owner(current_user):
        return AIStatusResponse(available=False, state="restricted")
    try:
        with trial.scope(current_user, "research"):
            provider = _active_llm_provider()
            info = provider.describe() if isinstance(provider, FallbackProvider) else None
        if info is None:
            info = {
                "available": bool(provider.is_available),
                "provider": type(provider).__name__.removesuffix("Provider").lower(),
                "model": getattr(provider, "model", "") or "",
            }
    except Exception:
        logger.exception("Failed to resolve active LLM provider")
        return AIStatusResponse(available=False)
    if getattr(current_user, "role", None) != "admin":
        if info.get("state") in ("quota", "auth"):
            info["state"] = "cooldown"
    else:
        _, url, cost = _PROVIDER_META.get(info["provider"], ("", "", ""))
        info.update(setup_url=url, monthly_cost_estimate=cost)
    if trial.enabled():
        info.update(trial.state())
        info["monthly_cost_estimate"] = "方舟标准 API" if trial.uses_ark() else "MiniMax 个人订阅"
    return AIStatusResponse(**info)


# ------------------------------------------------------------------
# Research Notes
# ------------------------------------------------------------------

@router.post("/notes/generate", response_model=NoteResponse)
def generate_research_note(
    req: GenerateNoteRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Generate an AI research note for an instrument."""
    with trial.scope(current_user, "research"):
        _require_ai()
        service = ResearchService(db)
        result = service.generate_daily_note(req.instrument_code, user_id=current_user.id)
    if result.is_error:
        # LLM provider failure -> 503 so caller can retry
        if result.error_code == "LLM_UNAVAILABLE":
            raise HTTPException(
                status_code=503,
                detail={
                    "error_code": result.error_code,
                    "error_message": result.error_message,
                },
            )
        # Other errors (INSTRUMENT_NOT_FOUND / INSUFFICIENT_DATA) -> 400
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": result.error_code,
                "error_message": result.error_message,
            },
        )
    record(db, current_user.id, "note_generated", "工作台")
    instrument = db.query(ETFInfo).filter(ETFInfo.code == result.note.instrument_code).first()
    return _note_to_response(
        result.note,
        name=instrument.name if instrument else None,
        name_zh=instrument.name_zh if instrument else None,
    )


@router.get("/notes", response_model=list[NoteResponse])
def list_my_research_notes(
    note_type: str | None = Query(None),
    symbol: str | None = Query(None, max_length=32),
    limit: int = Query(20, ge=1, le=50),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Read the owner's history, including when generation is offline."""
    notes = ResearchService(db).get_notes(
        user_id=current_user.id,
        instrument_code=symbol,
        note_type=note_type,
        limit=limit,
        offset=offset,
    )
    # Attach instrument names from the related ETFInfo rows.
    codes = {n.instrument_code for n in notes}
    instruments = {i.code: i for i in db.query(ETFInfo).filter(ETFInfo.code.in_(codes)).all()}
    return [
        _note_to_response(
            n,
            name=instrument.name if (instrument := instruments.get(n.instrument_code)) else None,
            name_zh=instrument.name_zh if instrument else None,
        )
        for n in notes
    ]


@router.get("/notes/{instrument_code}", response_model=list[NoteResponse])
def get_research_notes(
    instrument_code: str,
    note_type: str | None = Query(None),
    limit: int = Query(20, ge=1, le=50),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Read the owner's history for an instrument."""
    return list_my_research_notes(
        note_type=note_type,
        symbol=instrument_code,
        limit=limit,
        offset=offset,
        db=db,
        current_user=current_user,
    )


@router.delete("/notes/{note_id}")
def delete_research_note(
    note_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Delete a research note owned by the current user."""
    service = ResearchService(db)
    ok = service.delete_note(note_id, user_id=current_user.id)
    if not ok:
        raise HTTPException(status_code=404, detail="Note not found")
    record(db, current_user.id, "note_deleted", "工作台")
    return {"deleted": True}


# ------------------------------------------------------------------
# Sentiment Analysis
# ------------------------------------------------------------------

@router.get("/sentiment/{instrument_code}", response_model=SentimentResponse | None)
def get_sentiment(
    instrument_code: str,
    days: int = Query(7, ge=1, le=30),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get aggregate sentiment for an instrument."""
    service = SentimentService(db)
    result = service.get_aggregate_sentiment(instrument_code, lookback_days=days)
    if not result:
        return None
    return result


@router.post("/sentiment/{instrument_code}/ingest")
def ingest_sentiment(
    instrument_code: str,
    days: int = Query(3, ge=1, le=7),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Manually trigger news sentiment ingestion for an instrument."""
    _require_ai()
    service = SentimentService(db)
    try:
        count = service.ingest_finnhub_news(instrument_code, lookback_days=days)
    except SentimentFetchError as exc:
        # Provider failure: surface as 503 so the user knows it's not
        # "no data" but an actual upstream problem.
        raise HTTPException(
            status_code=503,
            detail={
                "error_code": "SENTIMENT_PROVIDER_UNAVAILABLE",
                "error_message": str(exc),
            },
        ) from exc
    return {"instrument_code": instrument_code, "articles_ingested": count}


# ------------------------------------------------------------------
# Sentiment data aggregation (by symbol)
# ------------------------------------------------------------------

def _iso_utc(value: datetime | None) -> str | None:
    """Serialize a naive-UTC datetime as an explicit UTC ISO-8601 string."""
    if value is None:
        return None
    value = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return value.isoformat(timespec="seconds")


def _sentiment_market_bucket(code: str | None) -> str:
    """Classify a ``SentimentData.instrument_code`` into a market bucket."""
    if not code:
        return "other"
    if code.endswith((".SH", ".SZ", ".BJ")):
        return "a_share"
    if code.endswith(".US"):
        return "us"
    if code.endswith("-US"):
        return "crypto"
    return "other"


@router.get("/sentiment-data/aggregate", response_model=SentimentDataAggregateResponse)
def sentiment_data_aggregate(
    days: int = Query(7, ge=1, le=30),
    market: str | None = Query(
        None,
        description="Filter by market bucket: cn_a (alias a_share) | us | crypto | all. Defaults to all.",
    ),
    limit: int = Query(100, ge=1, le=500),
    min_articles: int = Query(1, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Aggregate ``sentiment_data`` rows by instrument code.

    Returns a ranked list of symbols with average sentiment, label counts,
    a 14-day sparkline, and the latest title.  This is the backing endpoint
    for the SentimentOverview "按标的聚合" view.
    """
    as_of = datetime.now(UTC)
    rows = (
        SentimentService(db).scored_window(days, as_of=as_of)
        .filter(SentimentData.instrument_code.isnot(None))
        .all()
    )

    market_filter = (market or "all").lower()
    if market_filter == "cn_a":
        market_filter = "a_share"
    if market_filter != "all":
        rows = [
            r for r in rows
            if _sentiment_market_bucket(r.instrument_code) == market_filter
        ]

    # Group by symbol.
    from collections import defaultdict
    groups: dict[str, list[SentimentData]] = defaultdict(list)
    for r in rows:
        groups[r.instrument_code].append(r)

    # Apply minimum-article threshold and keep the most-mentioned symbols.
    eligible = [
        (code, items) for code, items in groups.items()
        if len(items) >= min_articles
    ]
    eligible.sort(key=lambda x: len(x[1]), reverse=True)
    eligible = eligible[:limit]

    codes = [code for code, _ in eligible]
    etf_rows = db.query(ETFInfo).filter(ETFInfo.code.in_(codes)).all()
    etf_by_code = {e.code: e for e in etf_rows}

    # Sparkline window: last 14 days, ascending, missing days padded with 0.
    # Keep the legacy UTC array for native clients. Web receives dated
    # Beijing observations including partial boundary days and explicit gaps.
    spark_end = as_of.date()
    local_offset = timedelta(hours=8)
    last_day = (as_of + local_offset - timedelta(microseconds=1)).date()
    first_day = (as_of + local_offset - timedelta(days=days)).date()
    spark_start = spark_end - timedelta(days=13)

    items: list[SentimentDataAggregateItem] = []
    for code, records in eligible:
        scores = [
            float(r.sentiment_score) for r in records
            if r.sentiment_score is not None
        ]
        avg_score = sum(scores) / len(scores)

        if avg_score > 0.2:
            label = "positive"
        elif avg_score < -0.2:
            label = "negative"
        else:
            label = "neutral"

        bull = sum(1 for r in records if r.sentiment_label == "positive")
        bear = sum(1 for r in records if r.sentiment_label == "negative")
        neutral = sum(1 for r in records if r.sentiment_label == "neutral")

        # Daily averages for the sparkline.
        daily: dict[Any, list[float]] = defaultdict(list)
        local_daily: dict[Any, list[float]] = defaultdict(list)
        for r in records:
            if r.published_at is None or r.sentiment_score is None:
                continue
            local_daily[(r.published_at + local_offset).date()].append(float(r.sentiment_score))
            day = r.published_at.date()
            if spark_start <= day <= spark_end:
                daily[day].append(float(r.sentiment_score))

        daily_scores = []
        for d in range((last_day - first_day).days + 1):
            day = first_day + timedelta(days=d)
            vals = local_daily.get(day, [])
            avg = round(sum(vals) / len(vals), 4) if vals else None
            daily_scores.append((day.isoformat(), avg, len(vals)))

        sparkline = []
        for d in range(14):
            day = spark_start + timedelta(days=d)
            vals = daily.get(day, [])
            sparkline.append(round(sum(vals) / len(vals), 4) if vals else 0.0)

        latest = max(records, key=lambda r: r.published_at or datetime.min)
        etf = etf_by_code.get(code)

        items.append(
            SentimentDataAggregateItem(
                instrument_code=code,
                count=len(records),
                avg_score=round(avg_score, 4),
                label=label,
                bull=bull,
                bear=bear,
                neutral=neutral,
                sparkline=sparkline,
                daily_scores=daily_scores,
                name=etf.name if etf else None,
                name_zh=etf.name_zh if etf else None,
                latest_title=latest.title,
                latest_published_at=_iso_utc(latest.published_at),
            )
        )

    return SentimentDataAggregateResponse(items=items)


# ------------------------------------------------------------------
# AI Chat
# ------------------------------------------------------------------

def _require_chat(actor: User, assistant: bool):
    if assistant:
        status = kimi_chat.state()
        if status != "available":
            raise HTTPException(status_code=503, detail=(
                kimi_chat.PAUSED if status == "chat_budget" else kimi_chat.UNAVAILABLE
            ))
        return
    with trial.scope(actor, "chat"):
        _require_ai()


def _send_chat(db, session_id, content, user_id, actor, request):
    service = ChatService(db)
    if request is not None:
        return service.send_message(session_id, content, user_id=user_id, assistant_request=request)
    with trial.scope(actor, "chat"):
        return service.send_message(session_id, content, user_id=user_id)


@router.post("/chat/sessions", response_model=ChatSessionResponse)
def create_chat_session(
    req: ChatSessionRequest | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Create a new AI chat session."""
    _require_chat(current_user, bool(req and req.assistant))
    service = ChatService(db)
    session = service.create_session(current_user.id, title=req.title if req else None)
    return _session_to_response(session)


@router.get("/chat/sessions", response_model=list[ChatSessionResponse])
def list_chat_sessions(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List all AI chat sessions for the current user."""
    service = ChatService(db)
    sessions = service.get_sessions(current_user.id)
    return [_session_to_response(s) for s in sessions]


@router.delete("/chat/sessions/{session_id}")
def delete_chat_session(
    session_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Delete a chat session."""
    service = ChatService(db)
    ok = service.delete_session(session_id, user_id=current_user.id)
    if not ok:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"deleted": True}


@router.post("/chat/sessions/{session_id}/messages", response_model=ChatMessageResponse)
def send_chat_message(
    session_id: int,
    req: ChatMessageRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Send a message in an AI chat session. Returns the AI response."""
    try:
        _require_chat(current_user, req.assistant_request is not None)
        msg = _send_chat(db, session_id, req.content, current_user.id, current_user, req.assistant_request)
    except ChatGenerationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return _message_to_response(msg)


@router.get("/chat/sessions/{session_id}/messages", response_model=list[ChatMessageResponse])
def get_chat_messages(
    session_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get all messages in a chat session."""
    service = ChatService(db)
    messages = service.get_messages(session_id, user_id=current_user.id)
    return [_message_to_response(m) for m in messages]


# ------------------------------------------------------------------
# AI Chat — streaming variant
# ------------------------------------------------------------------

# Chunk size (chars) and per-chunk delay used when the LLM provider does
# not expose true streaming. Tuned for an "AI-like" cadence: roughly
# 60-80 chars / second, ~20 ms pause between chunks.
_STREAM_CHUNK_SIZE = 4
_STREAM_CHUNK_DELAY_S = 0.02


def _sse(event: str, data: dict) -> str:
    """Format a single SSE frame with named ``event`` and JSON ``data``."""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def _chat_stream(
    session_id: int,
    content: str,
    db: Session,
    user_id: int,
    actor: User | None = None,
    assistant_request: UUID | None = None,
) -> AsyncGenerator[str, None]:
    """Yield SSE frames carrying the assistant reply in chunks.

    Strategy:
      1. Reuse ChatService.send_message to perform detection, context
         loading, LLM call, and message persistence (single source of truth).
      2. After persistence, fan the assistant content out as small text
         chunks so the frontend gets a true streaming experience without
         awaiting the full reply.

    Events:
      - ``meta``    -> {message_id, session_id, role, content_length}
      - ``delta``   -> {chunk: str} (multiple)
      - ``done``    -> {message_id} terminal success
      - ``error``   -> {error: str} on failure (also sent as done)
    """
    try:
        # Run synchronous LLM call + persistence in a worker thread so it
        # doesn't block the event loop while we stream chunks out.
        def _call() -> Any:
            return _send_chat(db, session_id, content, user_id, actor, assistant_request)

        msg = await asyncio.get_running_loop().run_in_executor(None, _call)
        text = msg.content or ""

        # Optional first frame: metadata about the persisted message.
        yield _sse(
            "meta",
            {
                "message_id": msg.id,
                "session_id": msg.session_id,
                "role": msg.role,
                "content_length": len(text),
            },
        )

        # Char-by-char chunked push (provider doesn't expose streaming).
        for i in range(0, len(text), _STREAM_CHUNK_SIZE):
            yield _sse("delta", {"chunk": text[i : i + _STREAM_CHUNK_SIZE]})
            await asyncio.sleep(_STREAM_CHUNK_DELAY_S)

        yield _sse("done", {"message_id": msg.id})
    except ChatGenerationError as exc:
        yield _sse("error", {"error": str(exc), "code": "GENERATION_FAILED"})
        yield _sse("done", {"message_id": None})
    except ValueError as exc:
        # Session not found (sent by ChatService).
        logger.info("Chat stream session-not-found: %s", exc)
        yield _sse("error", {"error": str(exc), "code": "SESSION_NOT_FOUND"})
        yield _sse("done", {"message_id": None})
    except Exception as exc:  # pragma: no cover - defensive
        logger.exception("Chat stream failure: %s", exc)
        yield _sse("error", {"error": "回答未完成，请检查会话。", "code": "STREAM_ERROR"})
        yield _sse("done", {"message_id": None})


@router.post("/chat/sessions/{session_id}/messages/stream")
async def stream_chat_message(
    session_id: int,
    req: ChatMessageRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Send a message and stream the assistant reply as Server-Sent Events.

    Reuses ``ChatService.send_message`` so context detection, data loading,
    and message persistence stay in one place. The SSE feed then pushes the
    persisted reply out in small text chunks so the UI can render a
    typewriter animation as the response arrives.

    Frontend usage:

        const resp = await fetch(
          `${API}/research/chat/sessions/${id}/messages/stream`,
          {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json',
              Authorization: `Bearer ${token}`,
            },
            body: JSON.stringify({ content }),
          },
        );
        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        // Parse ``event: xxx\\ndata: {json}\\n\\n`` frames...
    """
    _require_chat(current_user, req.assistant_request is not None)

    return StreamingResponse(
        _chat_stream(session_id, req.content, db, current_user.id, current_user, req.assistant_request),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _note_to_response(note, name: str | None = None, name_zh: str | None = None) -> NoteResponse:
    source = note.source_data if isinstance(getattr(note, "source_data", None), dict) else {}
    quote_date = source.get("latest_date")
    model = source.get("model")
    return NoteResponse(
        quote_date=quote_date if isinstance(quote_date, str) else None,
        generation_model=model if model in ("MiniMax-M4", "MiniMax-M3.1-Flash", "MiniMax-M3") else None,
        id=note.id,
        instrument_code=note.instrument_code,
        name=name,
        name_zh=name_zh,
        note_type=note.note_type,
        content=note.content,
        summary=note.summary,
        sentiment=note.sentiment,
        confidence=note.confidence,
        generated_at=note.generated_at.isoformat() if note.generated_at else None,
        created_at=note.created_at.isoformat() if note.created_at else None,
    )


def _session_to_response(session) -> ChatSessionResponse:
    return ChatSessionResponse(
        id=session.id,
        title=session.title,
        created_at=session.created_at.isoformat() if session.created_at else None,
        updated_at=session.updated_at.isoformat() if session.updated_at else None,
    )


def _message_to_response(msg) -> ChatMessageResponse:
    return ChatMessageResponse(
        id=msg.id,
        session_id=msg.session_id,
        role=msg.role,
        content=msg.content,
        created_at=msg.created_at.isoformat() if msg.created_at else None,
    )
