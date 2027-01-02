"""News API routes.

Exposes the ``news_article`` and ``news_article_symbol`` tables for
frontend consumers:

* ``GET  /news``                          — list + filter + paginate
* ``GET  /news/watchlist``                — list scoped to the user's favorites
* ``GET  /news/{article_id}``             — detail + linked symbols
* ``GET  /news/stats/sources``            — per-source ingestion volume (last 7d)
* ``GET  /news/health``                   — per-source diagnostics + scheduler status
* ``POST /news/{article_id}/fetch-content``  — Jina Reader full-text fetch
* ``POST /news/{article_id}/translate``   — LLM translate (en → zh), cached

All routes require a valid JWT. Crawler / scheduler backends hit the
DB directly via :mod:`app.services.news.normalizer` — these endpoints
are read-only (apart from the two POSTs above, which only fill derived
cache columns).
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

import redis
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel
from sqlalchemy import case, desc, func, or_, select
from sqlalchemy.orm import Session, defer

from app.api.deps import get_current_user, get_db
from app.config import get_settings
from app.core.redis_client import get_redis_client, redis_lock
from app.core.scheduler import get_scheduler_jobs, is_scheduler_running
from app.models.etf import ETFInfo
from app.models.etl import ETLLog
from app.models.favorite import UserFavorite
from app.schemas.auth import UserResponse
from app.services.llm import trial
from app.services.news._model_loader import NewsArticle, NewsArticleSymbol
from app.services.news.acceptance import HELD, admitted
from app.services.news.briefing import dashboard_briefing
from app.services.news.content_fetcher import ContentFetcher
from app.services.news.evidence import trusted_link
from app.services.news.observations import SOURCE_TO_JOB as _SOURCE_TO_JOB
from app.services.news.reading_evidence import BINDINGS, bound, eligible, rated, reason, receipt
from app.services.news.summary_quality import usable_summary
from app.services.news.translation_input import translation_restriction
from app.services.news.translation_service import (
    NewsTranslationService,
    TranslationChangedError,
    cached_translation,
)
from app.services.news.world_feeds import (
    FIELD_DESKS,
    INTERNATIONAL_DESKS,
    LINK_ONLY_SOURCES,
    MIXED_DESKS,
    SEA_SOURCES,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    tags=["news"],
    dependencies=[Depends(get_current_user)],
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# All concrete market buckets the news collectors have ever written
# into ``news_article.market``. ``global`` is a frontend-only sentinel
# (added in M22-2, 2026-07-04) — see ``_expand_market_filter`` below.
_GLOBAL_MARKETS: tuple[str, ...] = ("cn_a", "us", "crypto", "macro")


def _expand_market_filter(market: str | None) -> tuple[str | None, tuple[str, ...] | None]:
    """Translate the ``market`` query value into SQLAlchemy filter
    inputs.

    Returns ``(literal, tuple)``:
    - ``literal`` is set when the filter is an exact match (``"us"``).
    - ``tuple`` is set when the filter is a membership test (``"global"``).
    - Both are ``None`` when no filter is requested.

    The frontend sentinel ``"global"`` is mapped to the union of every
    concrete bucket the crawler has ever written so it surfaces every
    article regardless of market.
    """
    if not market:
        return None, None
    if market == "global":
        return None, _GLOBAL_MARKETS
    return market, None


# "world" is a discovery view. Source selection is not a political label.
_WORLD_DESKS = (
    *INTERNATIONAL_DESKS, "global_france24", "asen_france24_en", "asen_nyt_world",
    "asen_dw_world", "asen_npr_world", "asen_guardian_world",
)
_WORLD_TOPICS = (
    "geopolitics", "central_bank", "election", "trade_war", "sanction", "macro", "regulation",
)


# These are original-source tags. Never infer language from translated text.
LanguageFilter = Literal["zh", "en", "ja", "ko", "fr", "es", "de", "pt", "ru", "ar", "tr", "it", "vi", "id", "th", "ms", "fil", "tl", "km", "my", "lo", "other", "unknown"]
_LANGUAGE_CODES = ("zh", "cn", "en", "ja", "ko", "fr", "es", "de", "pt", "ru", "ar", "tr", "it", "vi", "id", "th", "ms", "fil", "tl", "km", "my", "lo")
_UNKNOWN_CODES = ("", "und", "unknown", "unk", "none", "null", "zxx", "auto")


def _filter_language(stmt, language: LanguageFilter | None):
    if language is None:
        return stmt
    tag = func.replace(func.lower(func.trim(func.coalesce(NewsArticle.language, ""))), "_", "-")
    # Compare complete primary subtags only, including zh-Hant and en_US.
    primary = case(
        (func.substr(tag, 3, 1) == "-", func.substr(tag, 1, 2)),
        (func.substr(tag, 4, 1) == "-", func.substr(tag, 1, 3)), else_=tag,
    )
    if language == "unknown":
        return stmt.where(primary.in_(_UNKNOWN_CODES))
    if language == "other":
        return stmt.where(primary.notin_(_LANGUAGE_CODES + _UNKNOWN_CODES))
    if language == "zh":
        return stmt.where(primary.in_(("zh", "cn")))
    if language in ("tl", "fil"):
        return stmt.where(primary.in_(("tl", "fil")))
    return stmt.where(primary == language)


def _event_filter(cats):
    selected = rated(NewsArticle) & NewsArticle.event_category.in_([c for c in cats if c!="unclassified"])
    if "unclassified" in cats:
        return or_(selected, rated(NewsArticle).is_not(True), NewsArticle.event_category.is_(None), NewsArticle.event_category=="")
    return selected


def _filter_market(stmt, market: str | None):
    if market=="open":
        return stmt
    if market in FIELD_DESKS:
        return stmt.where(NewsArticle.source.in_(FIELD_DESKS[market]))
    if market == "international":
        return stmt.where(NewsArticle.source.in_(_WORLD_DESKS))
    if market in ("sea", "sea_trade"):
        stmt = stmt.where(NewsArticle.source.in_(SEA_SOURCES))
        if market == "sea_trade":
            from app.services.news.trade import BUSINESS, CHINA, DIRECTION, REGION, TRADE

            title = func.lower(NewsArticle.title)
            stmt = stmt.where(
                title.regexp_match(CHINA),
                title.regexp_match(TRADE),
                or_(
                    title.regexp_match(REGION),
                    NewsArticle.source.in_(BUSINESS) & title.regexp_match(DIRECTION),
                ),
            )
        return stmt
    if market == "world":
        return stmt.where(or_(
            (NewsArticle.market == "macro") & NewsArticle.source.notin_(MIXED_DESKS),
            NewsArticle.source.in_(_WORLD_DESKS),
            rated(NewsArticle) & NewsArticle.event_category.in_(_WORLD_TOPICS),
        ))
    literal, in_list = _expand_market_filter(market)
    if literal is not None:
        return stmt.where(NewsArticle.market == literal)
    if in_list is not None:
        return stmt.where(NewsArticle.market.in_(in_list))
    return stmt


def _iso_utc(value: datetime | None) -> str | None:
    """Serialize a datetime as an explicit UTC ISO-8601 string.

    The ``news_article.published_at`` / ``fetched_at`` columns are
    stored as naive UTC values (the SQLAlchemy column type is plain
    ``DateTime`` without tz, but every crawler normalises to UTC in
    :class:`RawArticle` before insert). When those naive values flow
    through ``datetime.isoformat()`` they come out without a timezone
    suffix, which the frontend then interprets as local time and
    displays 8 hours late for Asia/Shanghai users.

    Always emit a ``+00:00`` suffix so the API contract is unambiguous:
    every datetime field returned by this router is UTC.
    """
    if value is None:
        return None
    value = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    # ``timespec='seconds'`` keeps the wire format compact while still
    # giving the frontend a sub-minute resolution.
    return value.isoformat(timespec="seconds")


def _article_to_dict(
    article: NewsArticle,
    symbols: list[str] | list[dict[str, Any]] | None = None,
    *, compact: bool = False, checked: bool | None = None, wire_line: bool = False, publisher_flash: bool = False,
) -> dict:
    """Render a :class:`NewsArticle` row as a JSON-safe dict.

    ``symbols`` may be either a list of internal codes (legacy callers
    such as ``list_news`` and ``list_watchlist_news``) or a list of dicts
    with ``symbol`` / ``name`` / ``name_zh`` / ``match_type`` (used by
    ``get_article``). Either form is normalised to the dict list shape
    expected by the frontend.
    """
    from app.services.news.acceptance import classify, usable

    check = receipt(article)
    meta = article.engagement if isinstance(article.engagement, dict) else {}
    if checked is None:
        why = reason(article)
    else:
        from app.services.news.source_backlog import ACTIONS, RESTRICTED
        from app.services.news.translation_input import YONHAP_SOURCES

        code = check.get("result")
        why = None
        if not checked:
            signals = check.get("signals")
            if article.source in YONHAP_SOURCES or check.get("ai_restricted"):
                why = "ai_restricted"
            elif isinstance(signals, dict) and signals.get("storage_clipped"):
                why = "storage_clipped"
            elif isinstance(code, str) and (code in ACTIONS or code in RESTRICTED):
                why = code
            else:
                why = "unverified"
    valid = why is None
    digest = check.get("sha256")
    has_rating = valid and digest and meta.get(BINDINGS[0]) == digest
    has_summary = valid and digest and meta.get(BINDINGS[1]) == digest
    if valid and ((article.importance is not None and not has_rating)
                  or (article.summary_zh and not has_summary)):
        why = "stale_analysis"
    quality = None if compact else classify(article)
    wire_line = wire_line if compact else quality == "wire_line" and article.duplicate_of is None
    if wire_line:
        quality = "wire_line"
    publisher_flash = publisher_flash if compact else why == "publisher_flash"
    if publisher_flash:
        quality = "flash"
    invalid = quality in HELD or quality in ("title_echo", "truncated", "ranking_tail")
    engagement = {k: v for k, v in meta.items() if k not in BINDINGS}
    if isinstance(engagement,dict) and "reading_check" in engagement:
        if not compact and not article.full_content:
            last = engagement["reading_check"]
            if isinstance(last,dict) and last.get("result") in ("access_notice","notice_only"):
                quality = last["result"]
                invalid = True
        engagement = {k:v for k,v in engagement.items() if k != "reading_check"}
    normalized_symbols: list[dict[str, Any]] = []
    if symbols:
        for item in symbols:
            if isinstance(item, str):
                normalized_symbols.append({"symbol": item})
            else:
                normalized_symbols.append(item)

    return {
        "id": article.id,
        "source": article.source,
        "source_id": article.source_id,
        "link_only": article.source in LINK_ONLY_SOURCES,
        "url": article.url,
        "title": article.title,
        # AI Chinese title translation (auto-filled at ingestion for
        # non-Chinese sources; ``None`` until the pipeline reaches the
        # row). The frontend renders ``title_zh ?? title`` and shows the
        # original as a subtitle / tooltip when a translation exists.
        "title_zh": article.title_zh,
        # AI one-sentence Chinese summary (方向 D, 2026-07-29,
        # ``news_summarize_10m`` drain job; ≥3-importance rows, all
        # languages). ``None`` until the job reaches the row. The feed
        # renders it as a single digest line under the title when present.
        "summary_zh": None if invalid or not has_summary else usable_summary(
            article.summary_zh, source=article.source, title=article.title,
            title_zh=article.title_zh,
        ),
        "summary": None if compact else usable(article.summary),
        # 2026-08-08 功能审计：以下 5 个字段模型有列但序列化遗漏，前端
        # NewsCard / News/detail 按必填读取，导致重要性星级、事件分类、
        # 情绪置信度/驱动词区块静默不渲染。
        "body": None if compact else usable(article.body),
        "importance": article.importance if has_rating else None,
        "event_category": article.event_category if has_rating else None,
        "sentiment_confidence": article.sentiment_confidence if has_rating else None,
        "sentiment_drivers": article.sentiment_drivers if has_rating else None,
        "author": article.author,
        "language": article.language,
        "market": article.market,
        "category": article.category,
        "published_at": _iso_utc(article.published_at),
        "fetched_at": _iso_utc(article.fetched_at),
        "duplicate_of":article.duplicate_of,
        "engagement": engagement,
        "content_quality": quality,
        "evidence_status": "flash" if wire_line or publisher_flash else "lead_only" if not valid else ("flash" if check["result"] == "flash" else "article"),
        "evidence_reason": None if wire_line or publisher_flash else why,
        "sentiment_score": article.sentiment_score if has_rating else None,
        "sentiment_label": article.sentiment_label if has_rating else None,
        "symbols": normalized_symbols,
        # Cache slots for the Jina Reader lazy-load feature. Rows where
        # ``ai_cleanup_status == "failed"`` only contain the title +
        # date in ``full_content`` (Jina could not extract the body) —
        # hide that noise so the detail page keeps showing the summary
        # and the "load full text" button stays available for a retry.
        "full_content": (
            article.full_content if not compact and not invalid and article.ai_cleanup_status != "failed" else None
        ),
        "full_content_fetched_at": (
            _iso_utc(article.full_content_fetched_at)
            if article.ai_cleanup_status != "failed" and quality != "ranking_tail"
            else None
        ),
        # The reader can compare a previous excerpt translation to a newer original.
        "translated_zh": None if compact or invalid else article.translated_zh,
        "translation_generated_at": _iso_utc(article.translation_generated_at),
        # AI-cleanup observability (M22-3, 2026-07-05). ``None`` when
        # the scheduler has not yet fetched this article; one of
        # ``cleaned | skipped | failed | not_attempted`` otherwise.
        # The frontend uses ``ai_cleanup_status`` to render the
        # "AI didn't work" alert bar on the detail page.
        "ai_cleaned_at": _iso_utc(article.ai_cleaned_at),
        "ai_cleanup_status": "failed" if quality == "ranking_tail" else article.ai_cleanup_status,
    }


def _parse_iso(value: str | None) -> datetime | None:
    """Parse an ISO-8601 datetime string. Returns ``None`` for empty/invalid."""
    if not value:
        return None
    try:
        # ``datetime.fromisoformat`` handles "Z" suffix only on 3.11+.
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        dt = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

def _search_clauses(q):
    for word in dict.fromkeys((q or "").split()):
        # Case folding a long article is needless for uncased terms such as 白酒.
        uncased = word.lower() == word.upper()
        yield or_(*((field.contains if uncased else field.icontains)(word, autoescape=True) for field in (
            NewsArticle.title, NewsArticle.title_zh, NewsArticle.summary, NewsArticle.summary_zh,
            NewsArticle.full_content,
        )))


def _page_items(db, rows, compact):
    links = {}
    if rows:
        query = (
            select(NewsArticleSymbol, ETFInfo.name, ETFInfo.name_zh)
            .outerjoin(ETFInfo, ETFInfo.code == NewsArticleSymbol.symbol)
            .where(NewsArticleSymbol.article_id.in_([r.id for r in rows]), trusted_link())
            .order_by(NewsArticleSymbol.confidence.desc(), NewsArticleSymbol.symbol)
        )
        for link, name, name_zh in db.execute(query):
            links.setdefault(link.article_id, []).append({
                "symbol": link.symbol, "match_type": link.match_type,
                "name": name or link.name, "name_zh": name_zh or link.name_zh,
            })
    # Check the bounded page in one query without loading deferred article bodies.
    good = set(db.scalars(select(NewsArticle.id).where(
        NewsArticle.id.in_([r.id for r in rows]), eligible(NewsArticle)
    ))) if rows and compact else set()
    from app.services.news.wire_line import matching_ids

    wires = [r.id for r in rows if r.source == "cls"] if compact else []
    singles = matching_ids(db, NewsArticle, NewsArticle.id.in_(wires)) if wires else set()
    candidates = [r.id for r in rows if r.source == "jiemian" and receipt(r).get("result") == "flash"] if compact else []
    flashes = {
        r.id for r in db.scalars(select(NewsArticle).where(NewsArticle.id.in_(candidates)))
        if reason(r) == "publisher_flash"
    } if candidates else set()
    return [_article_to_dict(r, links.get(r.id, []), compact=compact, wire_line=r.id in singles,
                             publisher_flash=r.id in flashes,
                             checked=r.id in good if compact else None) for r in rows]


@router.get("")
def list_news(
    compact: bool = False,
    market: str | None = Query(
        None,
        description=(
            "Filter by market. Allowed values: cn_a | us | crypto | macro | world | international | sea | sea_trade, "
            "or the frontend sentinel ``global`` which is mapped to "
            "the union of all concrete markets."
        ),
    ),
    symbol: str | None = Query(None, description="Filter by linked instrument code"),
    source: str | None = Query(None, description="Filter by source id (e.g. xinhua_rss)"),
    from_date: str | None = Query(None, description="ISO-8601 lower bound on published_at"),
    to_date: str | None = Query(None, description="ISO-8601 upper bound on published_at"),
    q: str | None = Query(
        None,
        max_length=200,
        description=(
            "Best-effort full-text search across title, summary and "
            "content. Empty / whitespace strings are ignored."
        ),
    ),
    importance_min: int | None = Query(None, ge=1, le=5, description="Minimum importance level (1-5)"),
    event_category: list[str] | None = Query(
        None,
        description=(
            "Filter by event_category. Repeatable. Allowed: "
            "earnings|m&a|product|macro|regulation|guidance|analyst|legal|rumor"
            "|geopolitics|central_bank|election|trade_war|sanction|other"
        ),
    ),
    page: int = Query(1, ge=1, description="1-indexed page number"),
    page_size: int = Query(20, ge=1, le=100, description="Page size (1-100)"),
    db: Session = Depends(get_db),
    lookahead: bool = False,
    language: LanguageFilter | None = None,
) -> dict:
    """List news articles with optional filters and pagination."""
    from_dt = _parse_iso(from_date)
    to_dt = _parse_iso(to_date)
    if from_date and from_dt is None:
        raise HTTPException(status_code=400, detail="from_date must be ISO-8601")
    if to_date and to_dt is None:
        raise HTTPException(status_code=400, detail="to_date must be ISO-8601")

    stmt = select(NewsArticle)
    count_stmt = select(func.count(NewsArticle.id))

    stmt = _filter_language(_filter_market(stmt.where(admitted(NewsArticle)), market), language)
    count_stmt = _filter_language(_filter_market(count_stmt.where(admitted(NewsArticle)), market), language)
    if source:
        stmt = stmt.where(NewsArticle.source == source)
        count_stmt = count_stmt.where(NewsArticle.source == source)
    if from_dt is not None:
        stmt = stmt.where(NewsArticle.published_at >= from_dt)
        count_stmt = count_stmt.where(NewsArticle.published_at >= from_dt)
    if to_dt is not None:
        stmt = stmt.where(NewsArticle.published_at <= to_dt)
        count_stmt = count_stmt.where(NewsArticle.published_at <= to_dt)
    for condition in _search_clauses(q):
        stmt, count_stmt = stmt.where(condition), count_stmt.where(condition)
    if symbol:
        # Subquery for the linked-symbol filter.
        sub = (
            select(NewsArticleSymbol.article_id)
            .where(trusted_link(), NewsArticleSymbol.symbol == symbol)
            .subquery()
        )
        stmt = stmt.where(NewsArticle.id.in_(select(sub.c.article_id)))
        count_stmt = count_stmt.where(NewsArticle.id.in_(select(sub.c.article_id)))
    if importance_min is not None:
        stmt = stmt.where(NewsArticle.importance >= importance_min, rated(NewsArticle))
        count_stmt = count_stmt.where(NewsArticle.importance >= importance_min, rated(NewsArticle))
    if event_category:
        # Allow free-form list to keep forward-compatible with new
        # categories added by the LLM prompt later (geopolitics,
        # central_bank, election, trade_war, sanction ...). Empty
        # strings are dropped so a frontend bug does not kill results.
        cats = [c for c in event_category if c]
        if cats:
            stmt = stmt.where(_event_filter(cats))
            count_stmt = count_stmt.where(_event_filter(cats))

    # The compact discovery feed uses one extra observation for infinite scroll.
    # Avoid counting the whole archive for each scroll or scanning large texts twice.
    preview = lookahead and compact and (language is not None or market in ("world", "international", "sea", "sea_trade",*FIELD_DESKS) or bool(q and q.strip()))
    if market=="open":
        # Limit the sampling frame before windowing. Only IDs enter the sort.
        end=to_dt or datetime.now(UTC).replace(tzinfo=None)
        picks=(stmt.with_only_columns(NewsArticle.id, NewsArticle.source, NewsArticle.published_at)
            .where(NewsArticle.published_at.between(end-timedelta(hours=24),end))
            .order_by(NewsArticle.published_at.desc(), NewsArticle.id.desc()).limit(15000).subquery())
        ranked=select(picks.c.id, func.row_number().over(partition_by=picks.c.source,
            order_by=(picks.c.published_at.desc(),picks.c.id.desc())).label("turn")).subquery()
        stmt=select(NewsArticle).join(ranked,ranked.c.id==NewsArticle.id).order_by(ranked.c.turn)
        count_stmt=select(func.count()).select_from(ranked)
        preview=compact and lookahead
    if compact:
        stmt = stmt.options(defer(NewsArticle.body), defer(NewsArticle.summary),
                            defer(NewsArticle.translated_zh), defer(NewsArticle.full_content))
    offset = (page - 1) * page_size
    rows = db.execute(
        stmt.order_by(NewsArticle.published_at.desc(), NewsArticle.id.desc())
        .offset(offset)
        .limit(page_size + int(preview))
    ).scalars().all()
    if preview and (rows or page == 1):
        total = offset + len(rows)
    else:
        total = db.execute(count_stmt).scalar() or 0
    has_more = len(rows) > page_size
    rows = rows[:page_size]

    items = _page_items(db, rows, compact)
    return {
        "items": items,
        "total_is_lower_bound": has_more,
        "page": page,
        "page_size": page_size,
        "total": int(total),
        "total_pages": (int(total) + page_size - 1) // page_size if total else 0,
    }


@router.get("/discovery")
def discovery_catalog():
    from app.services.news.discovery import catalog

    return {"feeds": catalog()}


@router.get("/replay")
def replay_headlines(
    at: datetime, source: str | None=Query(None,max_length=50),
    q: str | None=Query(None,max_length=80), db:Session=Depends(get_db)
):
    """Reconstruct the last day without later text, labels, ratings or rankings."""
    if at.tzinfo is None or at>datetime.now(UTC) or at.year<2000:
        raise HTTPException(422, "请选择有效的历史时点（含时区）")
    end=at.astimezone(UTC).replace(tzinfo=None)
    n=NewsArticle
    stmt=select(n.id,n.title,n.published_at,n.fetched_at,n.source).where(
        n.published_at>=end-timedelta(days=1),n.published_at<end,n.fetched_at<end)
    if source:
        stmt=stmt.where(n.source==source)
    if q and q.strip():
        stmt=stmt.where(func.lower(n.title).contains(q.strip().lower(),autoescape=True))
    rows=db.execute(stmt.order_by(n.published_at.desc(),n.id.desc()).limit(31)).all()
    return {"truncated":len(rows)>30, "items":[
        {"id":r.id,"source":r.source,"title":r.title,"published":_iso_utc(r.published_at),
        "received":_iso_utc(r.fetched_at)} for r in rows[:30]]}


@router.get("/market-events")
def get_market_events(db: Session = Depends(get_db)) -> dict:
    """Most recent high-importance macro events visible at this instant."""
    from app.services.news.market_events import market_events

    return market_events(db)


@router.get("/newsroom")
def newsroom(response: Response, db: Session = Depends(get_db)) -> dict:
    from app.services.news.newsroom import desk

    response.headers["Cache-Control"] = "private, no-store"
    return desk.snapshot(db)


@router.get("/reading-desk")
def get_reading_desk(db: Session = Depends(get_db)) -> dict:
    from app.services.news.reading import reading_desk

    return reading_desk(db)


@router.get("/briefing")
def get_briefing(db: Session = Depends(get_db), limit: int = Query(16, ge=1, le=100)) -> dict:
    """Latest 24 hours, with distinct model, title rule and chronological labels."""
    return dashboard_briefing(db, limit=limit)


@router.get("/watchlist")
def list_watchlist_news(
    compact: bool = False,
    q: str | None = Query(None, max_length=200),
    importance_min: int | None = Query(None, ge=1, le=5),
    market: str | None = Query(None, description="Filter by market (cn_a | us | crypto | macro | global | world | international | sea | sea_trade)"),
    source: str | None = Query(None, description="Filter by source id (e.g. xinhua_rss)"),
    from_date: str | None = Query(None, description="ISO-8601 lower bound on published_at"),
    to_date: str | None = Query(None, description="ISO-8601 upper bound on published_at"),
    event_category: list[str] | None = Query(
        None,
        description=(
            "Filter by event_category. Repeatable. Allowed: "
            "earnings|m&a|product|macro|regulation|guidance|analyst|legal|rumor"
            "|geopolitics|central_bank|election|trade_war|sanction|other"
        ),
    ),
    page: int = Query(1, ge=1, description="1-indexed page number"),
    page_size: int = Query(20, ge=1, le=100, description="Page size (1-100)"),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
    language: LanguageFilter | None = None,
) -> dict:
    """List news articles linked to the current user's favorites.

    Joins ``news_article_symbol`` against the user's ``user_favorite``
    rows. The response shape mirrors ``GET /news`` plus a ``watchlist``
    block that reports how many symbols were used and how many of them
    have at least one matching article — useful for surfacing
    "5 favorites, 28 articles" in the UI.
    """
    from_dt = _parse_iso(from_date)
    to_dt = _parse_iso(to_date)
    if from_date and from_dt is None:
        raise HTTPException(status_code=400, detail="from_date must be ISO-8601")
    if to_date and to_dt is None:
        raise HTTPException(status_code=400, detail="to_date must be ISO-8601")

    # Resolve the user's favorite codes up-front. An empty watchlist is
    # a legitimate state — return an empty page rather than 404 so the
    # frontend can render an empty-state.
    favorite_codes = [
        row[0]
        for row in db.execute(
            select(UserFavorite.etf_code).where(UserFavorite.username == user.username)
        ).all()
    ]
    if not favorite_codes:
        return {
            "items": [],
            "page": page,
            "page_size": page_size,
            "total": 0,
            "total_pages": 0,
            "watchlist": {
                "symbols": [],
                "symbols_with_news": 0,
                "total_articles": 0,
            },
        }

    # Subquery: article ids linked to any favorite code.
    linked_sub = (
        select(NewsArticleSymbol.article_id)
        .where(trusted_link(), NewsArticleSymbol.symbol.in_(favorite_codes))
        .distinct()
        .subquery()
    )

    stmt = select(NewsArticle).where(NewsArticle.id.in_(select(linked_sub.c.article_id)))
    count_stmt = (
        select(func.count(NewsArticle.id))
        .where(NewsArticle.id.in_(select(linked_sub.c.article_id)))
    )

    stmt = _filter_language(_filter_market(stmt.where(admitted(NewsArticle)), market), language)
    count_stmt = _filter_language(_filter_market(count_stmt.where(admitted(NewsArticle)), market), language)
    if source:
        stmt = stmt.where(NewsArticle.source == source)
        count_stmt = count_stmt.where(NewsArticle.source == source)
    if from_dt is not None:
        stmt = stmt.where(NewsArticle.published_at >= from_dt)
        count_stmt = count_stmt.where(NewsArticle.published_at >= from_dt)
    if to_dt is not None:
        stmt = stmt.where(NewsArticle.published_at <= to_dt)
        count_stmt = count_stmt.where(NewsArticle.published_at <= to_dt)
    if event_category:
        cats = [c for c in event_category if c]
        if cats:
            stmt = stmt.where(_event_filter(cats))
            count_stmt = count_stmt.where(_event_filter(cats))

    additional = list(_search_clauses(q))
    if importance_min is not None:
        additional.extend([NewsArticle.importance >= importance_min, rated(NewsArticle)])
    for condition in additional:
        stmt, count_stmt = stmt.where(condition), count_stmt.where(condition)
    total = db.execute(count_stmt).scalar() or 0
    if compact:
        stmt = stmt.options(defer(NewsArticle.body), defer(NewsArticle.summary),
                            defer(NewsArticle.translated_zh), defer(NewsArticle.full_content))
    rows = db.execute(
        stmt.order_by(NewsArticle.published_at.desc(), NewsArticle.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).scalars().all()

    items = _page_items(db, rows, compact)

    # Per-favorite coverage count — how many of the user's symbols
    # actually have at least one matching article within the current
    # filters. Used by the UI for the "自选标的 X 个 · 相关资讯 Y 条"
    # summary. We respect the same market/source/date filters so the
    # number tracks what the user is actually seeing on the page.
    covered_q = (
        select(NewsArticleSymbol.symbol)
        .join(NewsArticle, NewsArticle.id == NewsArticleSymbol.article_id)
        .where(trusted_link(), NewsArticleSymbol.symbol.in_(favorite_codes))
    )
    covered_q = _filter_language(_filter_market(covered_q.where(admitted(NewsArticle)), market), language)
    if source:
        covered_q = covered_q.where(NewsArticle.source == source)
    if from_dt is not None:
        covered_q = covered_q.where(NewsArticle.published_at >= from_dt)
    if to_dt is not None:
        covered_q = covered_q.where(NewsArticle.published_at <= to_dt)
    if event_category:
        cats = [c for c in event_category if c]
        if cats:
            covered_q = covered_q.where(_event_filter(cats))
    for condition in additional:
        covered_q = covered_q.where(condition)
    covered_set = {sym for (sym,) in db.execute(covered_q.distinct()).all()}

    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": int(total),
        "total_pages": (int(total) + page_size - 1) // page_size if total else 0,
        "watchlist": {
            "symbols": favorite_codes,
            "symbols_with_news": len(covered_set),
            "total_articles": int(total),
        },
    }


@router.get("/stats/sources")
def source_stats(db: Session = Depends(get_db)) -> dict:
    """Per-source ingestion counts for the last 7 days.

    Returns a dict ``{source: {total, last_7d, last_24h}}`` sorted by
    total descending. The numbers come straight from
    ``news_article.fetched_at`` so they reflect rows that were
    actually persisted.
    """
    now = datetime.now(tz=UTC)
    cutoff_7d = now - timedelta(days=7)
    cutoff_24h = now - timedelta(hours=24)

    rows = db.execute(
        select(
            NewsArticle.source,
            func.count(NewsArticle.id).label("total"),
            func.sum(
                case((NewsArticle.fetched_at >= cutoff_7d, 1), else_=0)
            ).label("last_7d"),
            func.sum(
                case((NewsArticle.fetched_at >= cutoff_24h, 1), else_=0)
            ).label("last_24h"),
        )
        .group_by(NewsArticle.source)
        .order_by(func.count(NewsArticle.id).desc())
    ).all()

    sources: list[dict[str, Any]] = []
    for source, total, last_7d, last_24h in rows:
        sources.append(
            {
                "source": source,
                "total": int(total or 0),
                "last_7d": int(last_7d or 0),
                "last_24h": int(last_24h or 0),
            }
        )
    return {
        "as_of": now.isoformat(),
        "sources": sources,
    }


# ---------------------------------------------------------------------------
# Diagnostics
# ---------------------------------------------------------------------------

class NewsWorkerStatus(BaseModel):
    """资讯 / 情绪 worker 的运行状态（由 ``/news/health`` 返回）.

    ``name`` 是 APScheduler 里的 ``job.id``；``label`` 和 ``schedule`` 是
    给前端展示用的中文映射。对没有直接 ``news_article.source`` 的情绪
    任务（如批量处理、低延迟、事件分类），``articles_24h`` 固定为 0。
    """

    name: str
    label: str
    schedule: str
    last_run: str | None
    last_status: str
    last_records: int | None
    last_error: str | None
    last_reason: str | None = None
    last_fetched: int | None = None
    last_feeds: dict[str, int] | None = None
    last_yahoo: dict[str, int] | None = None
    translation_60m: dict[str, int | str | None] | None = None
    source_mapped: bool = False
    articles_24h: int


# Worker job ids that the NewsHealth panel should render.  We match by
# keyword so new sources added to the scheduler are surfaced automatically,
# and we hard-code the display label + cadence for known jobs.
_WORKER_KEYWORDS: tuple[str, ...] = (
    "reddit",
    "coindesk",
    "wallstreetcn",
    "cointelegraph",
    "xueqiu",
    "sentiment",
    "categorization",
    "retail",
    "full_content",
    "cls",
    "marketwatch",
    "zerohedge",
    "seekingalpha",
    "ft_",
    "investing",
    "decrypt",
    "federal_reserve",
    "ecb",
    "bankofengland",
    "bbc_business",
    "arxiv",
    "wolfstreet",
    "calculatedrisk",
    "awealthofcommonsense",
    "ofdollarsanddata",
    "marginalrevolution",
    "ritholtz",
    "netinterest",
    "doomberg",
    "apricitas",
    "noahpinion",
    "econbrowser",
    "theovershoot",
    "quantpedia",
    "wechat_maobidao",
    "wechat_sixianggangyin",
    "wechat2rss",
    "wechat2b",
    "wechat3_",
    "indie_",
    "global_rss",
    "gind_",
    "zhx_",
    "zhb_",
    "asia_en",
    "asen_",
    "enf_",
    "ofc_",
    "zhm_",
    "edu_",
    "aicn_",
    "aius_",
    "summarize",
    "news_discovery_",
    "news_translate_",
    "news_sec_edgar_",
    "news_yahoo_",
    "news_cninfo_",
    "news_wechat_zeping_",
)

_WORKER_META: dict[str, dict[str, str]] = {
    "news_sec_edgar_30m": {"label": "SEC 公告资讯", "schedule": "每 30 分钟"},
    "news_yahoo_5m": {"label": "Yahoo · Finnhub", "schedule": "每 5 分钟"},
    "news_cninfo_10m": {"label": "已核实披露转资讯", "schedule": "每 10 分钟"},
    "news_wechat_zeping_15m": {"label": "公众号订阅", "schedule": "每 15 分钟"},
    "news_reddit_5m": {"label": "Reddit 散户讨论", "schedule": "每 5 分钟"},
    "news_wallstreetcn_5m": {"label": "华尔街见闻 7x24", "schedule": "每 5 分钟"},
    "news_coindesk_5m": {"label": "CoinDesk RSS", "schedule": "每 5 分钟"},
    "news_cointelegraph_5m": {"label": "Cointelegraph RSS", "schedule": "每 5 分钟"},
    "news_xueqiu_5m": {"label": "雪球 散户讨论", "schedule": "每 5 分钟"},
    "news_full_content_10m": {"label": "资讯全文抓取", "schedule": "每 10 分钟"},
    "news_translate_multilingual_1m": {"label": "多语标题与正文翻译", "schedule": "每分钟 · 批量"},
    "news_translate_10m": {"label": "资讯自动翻译", "schedule": "每 10 分钟"},
    "news_summarize_10m": {"label": "资讯AI摘要", "schedule": "每 10 分钟"},
    "sentiment_batch_30s": {"label": "情绪批量处理", "schedule": "每 30 秒"},
    "sentiment_low_latency_5m": {"label": "情绪低延迟处理", "schedule": "每 5 分钟"},
    "news_article_categorization_1m": {"label": "新闻事件分类", "schedule": "每 1 分钟"},
    "sentiment_retail_agg_30m": {"label": "散户讨论聚合", "schedule": "每 30 分钟"},
    "news_cls_5m": {"label": "财联社电报", "schedule": "每 5 分钟"},
    "news_marketwatch_10m": {"label": "MarketWatch RSS", "schedule": "每 10 分钟"},
    "news_zerohedge_15m": {"label": "ZeroHedge RSS", "schedule": "每 15 分钟"},
    "news_seekingalpha_10m": {"label": "Seeking Alpha RSS", "schedule": "每 10 分钟"},
    "news_ft_15m": {"label": "Financial Times RSS", "schedule": "每 15 分钟"},
    "news_investing_15m": {"label": "Investing.com RSS", "schedule": "每 15 分钟"},
    "news_decrypt_15m": {"label": "Decrypt RSS", "schedule": "每 15 分钟"},
    "news_federal_reserve_60m": {"label": "美联储新闻稿", "schedule": "每 60 分钟"},
    "news_ecb_60m": {"label": "欧洲央行新闻稿", "schedule": "每 60 分钟"},
    "news_bankofengland_60m": {"label": "英格兰银行新闻", "schedule": "每 60 分钟"},
    "news_bbc_business_15m": {"label": "BBC 商业 RSS", "schedule": "每 15 分钟"},
    "news_arxiv_qfin_360m": {"label": "arXiv 量化金融", "schedule": "每 6 小时"},
    # Independent blog / Substack sources (2026-07-27)
    "news_wolfstreet_30m": {"label": "Wolf Street 博客", "schedule": "每 30 分钟"},
    "news_calculatedrisk_30m": {"label": "Calculated Risk 宏观博客", "schedule": "每 30 分钟"},
    "news_awealthofcommonsense_30m": {"label": "A Wealth of Common Sense", "schedule": "每 30 分钟"},
    "news_ofdollarsanddata_30m": {"label": "Of Dollars and Data", "schedule": "每 30 分钟"},
    "news_marginalrevolution_30m": {"label": "Marginal Revolution", "schedule": "每 30 分钟"},
    "news_ritholtz_30m": {"label": "The Big Picture (Ritholtz)", "schedule": "每 30 分钟"},
    "news_netinterest_60m": {"label": "Net Interest 金融深度", "schedule": "每 60 分钟"},
    "news_doomberg_60m": {"label": "Doomberg 产业能源", "schedule": "每 60 分钟"},
    "news_apricitas_60m": {"label": "Apricitas Economics", "schedule": "每 60 分钟"},
    "news_noahpinion_60m": {"label": "Noahpinion", "schedule": "每 60 分钟"},
    "news_econbrowser_60m": {"label": "Econbrowser 学术宏观", "schedule": "每 60 分钟"},
    "news_theovershoot_60m": {"label": "The Overshoot 宏观研究", "schedule": "每 60 分钟"},
    "news_quantpedia_120m": {"label": "Quantpedia 量化研究", "schedule": "每 2 小时"},
    # WeChat OA via public wechat2rss mirror (2026-07-27)
    "news_wechat_maobidao_60m": {"label": "猫笔刀 (公众号镜像)", "schedule": "每 60 分钟"},
    "news_wechat_sixianggangyin_60m": {"label": "思想钢印 (公众号镜像)", "schedule": "每 60 分钟"},
    # wechat2rss public-mirror batches (2026-07-27, 90 accounts)
    "news_wechat2rss_a_60m": {"label": "公众号镜像 A 组 (11 号)", "schedule": "每 60 分钟"},
    "news_wechat2rss_b_60m": {"label": "公众号镜像 B 组 (11 号)", "schedule": "每 60 分钟"},
    "news_wechat2rss_c_60m": {"label": "公众号镜像 C 组 (11 号)", "schedule": "每 60 分钟"},
    "news_wechat2rss_d_60m": {"label": "公众号镜像 D 组 (11 号)", "schedule": "每 60 分钟"},
    "news_wechat2rss_e_60m": {"label": "公众号镜像 E 组 (11 号)", "schedule": "每 60 分钟"},
    "news_wechat2rss_f_60m": {"label": "公众号镜像 F 组 (11 号)", "schedule": "每 60 分钟"},
    "news_wechat2rss_g_60m": {"label": "公众号镜像 G 组 (11 号)", "schedule": "每 60 分钟"},
    "news_wechat2rss_h_60m": {"label": "公众号镜像 H 组 (11 号)", "schedule": "每 60 分钟"},
    "news_wechat2rss_i_60m": {"label": "公众号镜像 I 组 (2 号)", "schedule": "每 60 分钟"},
    # wechat2rss second-wave batches (2026-07-28, 103 accounts)
    "news_wechat2b_w2a_60m": {"label": "公众号二批 A 组 (11 号)", "schedule": "每 60 分钟"},
    "news_wechat2b_w2b_60m": {"label": "公众号二批 B 组 (11 号)", "schedule": "每 60 分钟"},
    "news_wechat2b_w2c_60m": {"label": "公众号二批 C 组 (11 号)", "schedule": "每 60 分钟"},
    "news_wechat2b_w2d_60m": {"label": "公众号二批 D 组 (11 号)", "schedule": "每 60 分钟"},
    "news_wechat2b_w2e_60m": {"label": "公众号二批 E 组 (11 号)", "schedule": "每 60 分钟"},
    "news_wechat2b_w2f_60m": {"label": "公众号二批 F 组 (11 号)", "schedule": "每 60 分钟"},
    "news_wechat2b_w2g_60m": {"label": "公众号二批 G 组 (11 号)", "schedule": "每 60 分钟"},
    "news_wechat2b_w2h_60m": {"label": "公众号二批 H 组 (11 号)", "schedule": "每 60 分钟"},
    "news_wechat2b_w2i_60m": {"label": "公众号二批 I 组 (11 号)", "schedule": "每 60 分钟"},
    "news_wechat2b_w2j_60m": {"label": "公众号二批 J 组 (4 号)", "schedule": "每 60 分钟"},
    # wechat2rss third-wave batches (2026-07-29, 22 accounts)
    "news_wechat3_w3a_60m": {"label": "公众号三批 A 组 (8 号)", "schedule": "每 60 分钟"},
    "news_wechat3_w3b_60m": {"label": "公众号三批 B 组 (8 号)", "schedule": "每 60 分钟"},
    "news_wechat3_w3c_60m": {"label": "公众号三批 C 组 (6 号)", "schedule": "每 60 分钟"},
    # Independent non-WeChat batches (2026-07-28, 144 sources)
    "news_indie_a_60m": {"label": "独立源 A 组 (11 源)", "schedule": "每 60 分钟"},
    "news_indie_b_60m": {"label": "独立源 B 组 (11 源)", "schedule": "每 60 分钟"},
    "news_indie_c_60m": {"label": "独立源 C 组 (11 源)", "schedule": "每 60 分钟"},
    "news_indie_d_60m": {"label": "独立源 D 组 (11 源)", "schedule": "每 60 分钟"},
    "news_indie_e_60m": {"label": "独立源 E 组 (11 源)", "schedule": "每 60 分钟"},
    "news_indie_f_60m": {"label": "独立源 F 组 (11 源)", "schedule": "每 60 分钟"},
    "news_indie_g_60m": {"label": "独立源 G 组 (11 源)", "schedule": "每 60 分钟"},
    "news_indie_h_60m": {"label": "独立源 H 组 (11 源)", "schedule": "每 60 分钟"},
    "news_indie_i_60m": {"label": "独立源 I 组 (11 源)", "schedule": "每 60 分钟"},
    "news_indie_j_60m": {"label": "独立源 J 组 (11 源)", "schedule": "每 60 分钟"},
    "news_indie_k_60m": {"label": "独立源 K 组 (11 源)", "schedule": "每 60 分钟"},
    "news_indie_l_60m": {"label": "独立源 L 组 (11 源)", "schedule": "每 60 分钟"},
    "news_indie_m_60m": {"label": "独立源 M 组 (11 源)", "schedule": "每 60 分钟"},
    "news_indie_n_60m": {"label": "独立源 N 组 (1 源)", "schedule": "每 60 分钟"},
    # Global multi-language RSS batches (2026-07-28, 125 sources)
    "news_discovery_10m": {"label": "全球观察 · 原题轮询", "schedule": "每 10 分钟一组，每源约 1 小时"},
    "news_global_rss_a_60m": {"label": "全球多语 RSS A 组", "schedule": "每 60 分钟"},
    "news_global_rss_b_60m": {"label": "全球多语 RSS B 组", "schedule": "每 60 分钟"},
    "news_global_rss_c_60m": {"label": "全球多语 RSS C 组", "schedule": "每 60 分钟"},
    "news_global_rss_d_60m": {"label": "全球多语 RSS D 组", "schedule": "每 60 分钟"},
    "news_global_rss_e_60m": {"label": "全球多语 RSS E 组", "schedule": "每 60 分钟"},
    "news_global_rss_f_60m": {"label": "全球多语 RSS F 组", "schedule": "每 60 分钟"},
    "news_global_rss_g_60m": {"label": "全球多语 RSS G 组", "schedule": "每 60 分钟"},
    "news_global_rss_h_60m": {"label": "全球多语 RSS H 组", "schedule": "每 60 分钟"},
    "news_global_rss_i_60m": {"label": "全球多语 RSS I 组", "schedule": "每 60 分钟"},
    "news_global_rss_j_60m": {"label": "全球多语 RSS J 组", "schedule": "每 60 分钟"},
    "news_global_rss_k_60m": {"label": "全球多语 RSS K 组", "schedule": "每 60 分钟"},
    "news_global_rss_l_60m": {"label": "全球多语 RSS L 组（含可选国际栏目）", "schedule": "每 60 分钟"},
    # Global English indie batches (2026-07-28, 104 sources)
    "news_gind_o_60m": {"label": "全球独立源 O 组 (11 源)", "schedule": "每 60 分钟"},
    "news_gind_p_60m": {"label": "全球独立源 P 组 (11 源)", "schedule": "每 60 分钟"},
    "news_gind_q_60m": {"label": "全球独立源 Q 组 (11 源)", "schedule": "每 60 分钟"},
    "news_gind_r_60m": {"label": "全球独立源 R 组 (11 源)", "schedule": "每 60 分钟"},
    "news_gind_s_60m": {"label": "全球独立源 S 组 (11 源)", "schedule": "每 60 分钟"},
    "news_gind_t_60m": {"label": "全球独立源 T 组 (11 源)", "schedule": "每 60 分钟"},
    "news_gind_u_60m": {"label": "全球独立源 U 组 (11 源)", "schedule": "每 60 分钟"},
    "news_gind_v_60m": {"label": "全球独立源 V 组 (11 源)", "schedule": "每 60 分钟"},
    "news_gind_w_60m": {"label": "全球独立源 W 组 (11 源)", "schedule": "每 60 分钟"},
    "news_gind_x_60m": {"label": "全球独立源 X 组 (5 源)", "schedule": "每 60 分钟"},
    # Chinese podcast batches (2026-07-29, 40 sources)
    "news_zhx_a_60m": {"label": "中文播客 A 组 (10 源)", "schedule": "每 60 分钟"},
    "news_zhx_b_60m": {"label": "中文播客 B 组 (10 源)", "schedule": "每 60 分钟"},
    "news_zhx_c_60m": {"label": "中文播客 C 组 (10 源)", "schedule": "每 60 分钟"},
    "news_zhx_d_60m": {"label": "中文播客 D 组 (10 源)", "schedule": "每 60 分钟"},
    "news_zhb_a_60m": {"label": "中文博客 A 组 (10 源)", "schedule": "每 60 分钟"},
    "news_zhb_b_60m": {"label": "中文博客 B 组 (10 源)", "schedule": "每 60 分钟"},
    "news_zhb_c_60m": {"label": "中文博客 C 组 (10 源)", "schedule": "每 60 分钟"},
    "news_zhb_d_60m": {"label": "中文博客 D 组 (8 源)", "schedule": "每 60 分钟"},
    # Asia-focused English RSS batches (2026-07-28, 176 sources)
    "news_asia_en_a_60m": {"label": "亚洲英文财经 RSS A 组 (11 源)", "schedule": "每 60 分钟"},
    "news_asia_en_b_60m": {"label": "亚洲英文财经 RSS B 组 (11 源)", "schedule": "每 60 分钟"},
    "news_asia_en_c_60m": {"label": "亚洲英文财经 RSS C 组 (11 源)", "schedule": "每 60 分钟"},
    "news_asia_en_d_60m": {"label": "亚洲英文财经 RSS D 组 (11 源)", "schedule": "每 60 分钟"},
    "news_asia_en_e_60m": {"label": "亚洲英文财经 RSS E 组 (11 源)", "schedule": "每 60 分钟"},
    "news_asia_en_f_60m": {"label": "亚洲英文财经 RSS F 组 (11 源)", "schedule": "每 60 分钟"},
    "news_asia_en_g_60m": {"label": "亚洲英文财经 RSS G 组 (11 源)", "schedule": "每 60 分钟"},
    "news_asia_en_h_60m": {"label": "亚洲英文财经 RSS H 组 (11 源)", "schedule": "每 60 分钟"},
    "news_asia_en_i_60m": {"label": "亚洲英文财经 RSS I 组 (11 源)", "schedule": "每 60 分钟"},
    "news_asia_en_j_60m": {"label": "亚洲英文财经 RSS J 组 (11 源)", "schedule": "每 60 分钟"},
    "news_asia_en_k_60m": {"label": "亚洲英文财经 RSS K 组 (11 源)", "schedule": "每 60 分钟"},
    "news_asia_en_l_60m": {"label": "亚洲英文财经 RSS L 组 (11 源)", "schedule": "每 60 分钟"},
    "news_asia_en_m_60m": {"label": "亚洲英文财经 RSS M 组 (11 源)", "schedule": "每 60 分钟"},
    "news_asia_en_n_60m": {"label": "亚洲英文财经 RSS N 组 (11 源)", "schedule": "每 60 分钟"},
    "news_asia_en_o_60m": {"label": "亚洲英文财经 RSS O 组 (11 源)", "schedule": "每 60 分钟"},
    "news_asia_en_p_60m": {"label": "亚洲英文财经 RSS P 组 (11 源)", "schedule": "每 60 分钟"},
    # English finance batches (2026-08-02, 57 sources, a-f)
    "news_enf_a_60m": {"label": "英文财经 A 组 (10 源)", "schedule": "每 60 分钟"},
    "news_enf_b_60m": {"label": "英文财经 B 组 (10 源)", "schedule": "每 60 分钟"},
    "news_enf_c_60m": {"label": "英文财经 C 组 (10 源)", "schedule": "每 60 分钟"},
    "news_enf_d_60m": {"label": "英文财经 D 组 (10 源)", "schedule": "每 60 分钟"},
    "news_enf_e_60m": {"label": "英文财经 E 组 (10 源)", "schedule": "每 60 分钟"},
    "news_enf_f_60m": {"label": "英文财经 F 组 (6 源)", "schedule": "每 60 分钟"},
    # Official institution + industry vertical batches (2026-08-02, 56 sources, a-f)
    "news_ofc_a_60m": {"label": "官方机构 A 组 (10 源)", "schedule": "每 60 分钟"},
    "news_ofc_b_60m": {"label": "官方机构 B 组 (10 源)", "schedule": "每 60 分钟"},
    "news_ofc_c_60m": {"label": "官方机构+智库 C 组 (10 源)", "schedule": "每 60 分钟"},
    "news_ofc_d_60m": {"label": "行业垂直 D 组 (10 源)", "schedule": "每 60 分钟"},
    "news_ofc_e_60m": {"label": "行业垂直 E 组 (10 源)", "schedule": "每 60 分钟"},
    "news_ofc_f_60m": {"label": "行业垂直 F 组 (6 源)", "schedule": "每 60 分钟"},
    # Chinese media / Asia / crypto increment batches (2026-08-02, 58 sources, a-f)
    "news_zhm_a_60m": {"label": "中文媒体·港台 A 组 (10 源)", "schedule": "每 60 分钟"},
    "news_zhm_b_60m": {"label": "中文媒体·日本 B 组 (10 源)", "schedule": "每 60 分钟"},
    "news_zhm_c_60m": {"label": "日韩媒体 C 组 (10 源)", "schedule": "每 60 分钟"},
    "news_zhm_d_60m": {"label": "韩·东南亚 D 组 (10 源)", "schedule": "每 60 分钟"},
    "news_zhm_e_60m": {"label": "加密媒体 E 组 (10 源)", "schedule": "每 60 分钟"},
    "news_zhm_f_60m": {"label": "加密媒体 F 组 (8 源)", "schedule": "每 60 分钟"},
    # Investment education batches (2026-08-02, 17 sources, a-b)
    "news_edu_a_60m": {"label": "投资科普 A 组 (10 源)", "schedule": "每 60 分钟"},
    "news_edu_b_60m": {"label": "投资科普 B 组 (7 源)", "schedule": "每 60 分钟"},
    # AI 产业链批次 (2026-08-04)：中文 37 源 a-d + 英文 99 源 a-j
    "news_aicn_a_60m": {"label": "AI链-中文 A 组 (9 源)", "schedule": "每 60 分钟"},
    "news_aicn_b_60m": {"label": "AI链-中文 B 组 (10 源)", "schedule": "每 60 分钟"},
    "news_aicn_c_60m": {"label": "AI链-中文 C 组 (10 源)", "schedule": "每 60 分钟"},
    "news_aicn_d_60m": {"label": "AI链-中文 D 组 (7 源)", "schedule": "每 60 分钟"},
    "news_aius_a_60m": {"label": "AI链-英文 A 组 (10 源)", "schedule": "每 60 分钟"},
    "news_aius_b_60m": {"label": "AI链-英文 B 组 (10 源)", "schedule": "每 60 分钟"},
    "news_aius_c_60m": {"label": "AI链-英文 C 组 (10 源)", "schedule": "每 60 分钟"},
    "news_aius_d_60m": {"label": "AI链-英文 D 组 (10 源)", "schedule": "每 60 分钟"},
    "news_aius_e_60m": {"label": "AI链-英文 E 组 (10 源)", "schedule": "每 60 分钟"},
    "news_aius_f_60m": {"label": "AI链-英文 F 组 (10 源)", "schedule": "每 60 分钟"},
    "news_aius_g_60m": {"label": "AI链-英文 G 组 (10 源)", "schedule": "每 60 分钟"},
    "news_aius_h_60m": {"label": "AI链-英文 H 组 (10 源)", "schedule": "每 60 分钟"},
    "news_aius_i_60m": {"label": "AI链-英文 I 组 (10 源)", "schedule": "每 60 分钟"},
    "news_aius_j_60m": {"label": "AI链-英文 J 组 (9 源)", "schedule": "每 60 分钟"},
}

# Map a worker job id to the ``news_article.source`` it writes.  Only
# source-type crawlers have this mapping; sentiment-only jobs have none.
_WORKER_JOB_TO_SOURCE: dict[str, str] = {
    "news_reddit_5m": "reddit",
    "news_yahoo_5m": "yahoo_finance",
    "news_sec_edgar_30m": "sec_edgar",
    "news_coindesk_5m": "coindesk",
    "news_wallstreetcn_5m": "wallstreetcn",
    "news_cointelegraph_5m": "cointelegraph",
    "news_xueqiu_5m": "xueqiu",
    "news_cls_5m": "cls",
    "news_marketwatch_10m": "marketwatch",
    "news_zerohedge_15m": "zerohedge",
    "news_seekingalpha_10m": "seekingalpha",
    "news_ft_15m": "ft",
    "news_investing_15m": "investing",
    "news_decrypt_15m": "decrypt",
    "news_federal_reserve_60m": "federal_reserve",
    "news_ecb_60m": "ecb",
    "news_bankofengland_60m": "bankofengland",
    "news_bbc_business_15m": "bbc_business",
    "news_arxiv_qfin_360m": "arxiv_qfin",
    "news_wolfstreet_30m": "wolfstreet",
    "news_calculatedrisk_30m": "calculatedrisk",
    "news_awealthofcommonsense_30m": "awealthofcommonsense",
    "news_ofdollarsanddata_30m": "ofdollarsanddata",
    "news_marginalrevolution_30m": "marginalrevolution",
    "news_ritholtz_30m": "ritholtz",
    "news_netinterest_60m": "netinterest",
    "news_doomberg_60m": "doomberg",
    "news_apricitas_60m": "apricitas",
    "news_noahpinion_60m": "noahpinion",
    "news_econbrowser_60m": "econbrowser",
    "news_theovershoot_60m": "theovershoot",
    "news_quantpedia_120m": "quantpedia",
    "news_wechat_maobidao_60m": "wechat_maobidao",
    "news_wechat_sixianggangyin_60m": "wechat_sixianggangyin",
}


def _worker_articles_24h(db: Session, job_id: str) -> int:
    """Count articles written by ``job_id``'s source in the last 24h."""
    source = _WORKER_JOB_TO_SOURCE.get(job_id)
    if not source:
        return 0
    cutoff = datetime.now(tz=UTC) - timedelta(hours=24)
    return (
        db.execute(
            select(func.count(NewsArticle.id)).where(
                NewsArticle.source == source,
                NewsArticle.fetched_at >= cutoff,
            )
        ).scalar()
        or 0
    )


_WORKER_REASONS = {
    "no_articles", "missing_credentials", "invalid_credentials", "auth_unavailable",
    "generation_busy", "subscription_cooldown",
    "personal_trial", "provider_unavailable", "http_403_cooldown", "connection_cooldown",
    "no_due_feeds", "feed_errors", "feed_cooldown", "lock_busy",
    "lock_in_use", "no_recent_verified_filings", "write_error", "symbol_error",
}


_TRANSLATION_JOB = "news_translate_multilingual_1m"
_SAFE_ERRORS = frozenset({
    "BatchRejected", "TrialPaused", "OutputTruncated", "TimeoutError", "ReadTimeout",
    "ConnectTimeout", "PoolTimeout", "ConnectError", "ReadError", "RemoteProtocolError",
    "HTTPStatusError", "OperationalError", "IntegrityError", "ValueError", "RuntimeError",
    "JSONDecodeError", "UnicodeDecodeError", "DataError", "KeyError", "TypeError",
})


def _health_error(raw: str | None) -> str | None:
    """Old ETL rows can contain unbounded provider details. Never relay free text."""
    if not raw:
        return None
    if raw in _SAFE_ERRORS or re.fullmatch(r"HTTP [1-5][0-9]{2}", raw):
        return raw
    return "未分类异常"


def _translation_window(db: Session, now: datetime) -> dict[str, Any]:
    """Completed ETL runs by finish time. Counts are row writes, not distinct articles."""
    succeeded = ETLLog.status == "success"
    failed = ETLLog.status == "failed"
    skipped = ETLLog.status == "skipped"
    valid = succeeded & (ETLLog.records_count >= 0)
    reason = ETLLog.extra_data["reason"].as_string()
    row = db.execute(
        select(
            func.count().label("completed"),
            func.coalesce(func.sum(ETLLog.records_count).filter(valid), 0).label("written"),
            (func.count().filter(succeeded) - func.count().filter(valid)).label("unknown_counts"),
            func.count().filter(failed).label("failed"),
            func.count().filter(failed, ETLLog.error_msg == "BatchRejected").label("rejected"),
            func.count().filter(skipped).label("skipped"),
            func.count().filter(skipped, reason == "subscription_cooldown").label("cooldown"),
            func.count().filter(skipped, reason == "generation_busy").label("busy"),
            func.max(ETLLog.end_time).filter(succeeded, ETLLog.records_count > 0).label("last_write_at"),
        ).where(
            ETLLog.job_name == _TRANSLATION_JOB,
            ETLLog.status.in_(("success", "skipped", "failed")),
            ETLLog.end_time >= now - timedelta(hours=1),
            ETLLog.end_time < now,
        )
    ).mappings().one()
    return {**row, "last_write_at": _iso_utc(row["last_write_at"])}


def _worker_status_row(db: Session, job_id: str, job_name: str) -> dict[str, Any]:
    """Build a ``NewsWorkerStatus`` dict for a single scheduler job."""
    meta = _WORKER_META.get(
        job_id, {"label": job_name or job_id, "schedule": "unknown"}
    )
    if job_id == "news_summarize_10m":
        from app.services.llm import trial

        if trial.spaced_news():
            meta = {**meta, "schedule": "每 3 分钟"}
    last_run = (
        db.query(ETLLog)
        .filter(ETLLog.job_name == job_id)
        .order_by(desc(ETLLog.created_at), desc(ETLLog.id))
        .first()
    )
    if last_run is None:
        return {
            "name": job_id,
            "label": meta["label"],
            "schedule": meta["schedule"],
            "last_run": None,
            "source_mapped": job_id in _WORKER_JOB_TO_SOURCE,
            "last_status": "never_run",
            "last_records": None,
            "last_error": None,
            "articles_24h": _worker_articles_24h(db, job_id),
        }

    status = last_run.status
    metadata = last_run.extra_data if isinstance(last_run.extra_data, dict) else {}
    reason = metadata.get("reason") or metadata.get("skip_reason")
    fetched = metadata.get("fetched")
    feeds = None
    if job_id.startswith("news_global_rss_") or job_id == "news_discovery_10m":
        counts = {k: metadata.get(k) for k in ("attempted", "errors", "deferred")}
        if all(type(n) is int and n >= 0 for n in counts.values()):
            feeds = counts
    if status not in ("success", "failed", "running", "skipped", "partial"):
        status = "unknown"

    yahoo = None
    if job_id == "news_yahoo_5m" and isinstance(metadata.get("yahoo"), dict):
        from dataclasses import fields

        from app.services.news.sources.yahoo_rss import YahooPoll

        stats = {f.name: metadata["yahoo"].get(f.name) for f in fields(YahooPoll)}
        if all(type(n) is int and n >= 0 for n in stats.values()):
            yahoo = stats

    error = _health_error(last_run.error_msg)
    if job_id == "news_translate_multilingual_1m":
        error = {
            "invalid_response": "翻译结果格式无效",
            "fields_rejected": "译文字段未通过校验",
            "fields_missing": "翻译结果缺少字段",
        }.get(last_run.error_msg, error)
    if job_id == "news_summarize_10m":
        error = {
            "processing_error": "摘要处理异常",
            "model_failure": "摘要生成未返回有效内容",
            "invalid_summary": "摘要未通过中文与格式检查",
        }.get(last_run.error_msg, error)

    return {
        "name": job_id,
        "label": meta["label"],
        "schedule": meta["schedule"],
        "last_run": _iso_utc(last_run.end_time or last_run.start_time),
        "source_mapped": job_id in _WORKER_JOB_TO_SOURCE,
        "last_reason": reason if isinstance(reason, str) and reason in _WORKER_REASONS else None,
        "last_feeds": feeds,
        "last_yahoo": yahoo,
        "last_fetched": fetched if type(fetched) is int and fetched >= 0 else None,
        "last_status": status,
        "last_records": last_run.records_count,
        "last_error": error,
        "articles_24h": _worker_articles_24h(db, job_id),
    }


# News source identifiers used in ``NewsArticle.source``. Kept in sync
# with ``app/services/news/sources/*.py`` ``source_name`` declarations.
# NOTE: xinhua_rss is temporarily omitted because its public RSS endpoints
# return 404.
_NEWS_SOURCES: list[str] = [
    "hk_isd_zh",
    "cn_nea",
    "cn_cas_yx",
    "cn_cas_office",
    "cn_tj_gov",
    "uk_gov_news",
    "cn_zyshgzb",
    "cninfo",
    "sina_finance",
    "wechat_zeping",
    "yahoo_finance",
    "cnbc",
    "sec_edgar",
    "reddit",
    "xueqiu",
    "coindesk",
    "wallstreetcn",
    "cointelegraph",
    "cls",
    "marketwatch",
    "zerohedge",
    "seekingalpha",
    "ft",
    "investing",
    "decrypt",
    "federal_reserve",
    "ecb",
    "bankofengland",
    "bbc_business",
    "arxiv_qfin",
]

def _source_health_row(db: Session, source: str) -> dict[str, Any]:
    """Build the diagnostics row for a single NewsArticle source."""
    now = datetime.now(tz=UTC)
    cutoff_24h = now - timedelta(hours=24)

    # Aggregate total + last 24h + latest published_at + latest fetched_at
    # in a single query so we don't N+1 the DB.
    agg_row = db.execute(
        select(
            func.count(NewsArticle.id).label("total"),
            func.sum(case((NewsArticle.fetched_at >= cutoff_24h, 1), else_=0)).label(
                "last_24h"
            ),
            func.max(NewsArticle.published_at).label("last_published_at"),
            func.max(NewsArticle.fetched_at).label("last_fetched_at"),
        ).where(NewsArticle.source == source)
    ).one()

    total = int(agg_row.total or 0)
    last_24h = int(agg_row.last_24h or 0)
    last_published_at = agg_row.last_published_at
    last_fetched_at = agg_row.last_fetched_at

    # Latest etl_log row for the matching scheduler job (if any).
    job_id = _SOURCE_TO_JOB.get(source)
    etl: dict[str, Any] | None = None
    if job_id:
        last_run = (
            db.query(ETLLog)
            .filter(ETLLog.job_name == job_id)
            .order_by(desc(ETLLog.created_at), desc(ETLLog.id))
            .first()
        )
        if last_run is not None:
            etl = {
                "status": last_run.status,
                "records": last_run.records_count,
                "error_msg": _health_error(last_run.error_msg),
                "finished_at": _iso_utc(last_run.end_time),
                "started_at": _iso_utc(last_run.start_time),
            }

    return {
        "source": source,
        "job_id": job_id,
        "total": total,
        "last_24h": last_24h,
        "last_published_at": _iso_utc(last_published_at),
        "last_fetched_at": _iso_utc(last_fetched_at),
        "latest_etl": etl,
    }


@router.get("/health/press")
def press_inventory(
    db: Session = Depends(get_db),
    current_user: UserResponse = Depends(get_current_user),
) -> dict[str, Any]:
    if getattr(current_user, "role", None) != "admin":
        raise HTTPException(403, "仅管理员可查看采集覆盖核对")
    from app.services.news.press_registry import snapshot

    return snapshot(db)


@router.get("/health")
def news_health(
    db: Session = Depends(get_db),
    current_user: UserResponse = Depends(get_current_user),
) -> dict[str, Any]:
    """Per-source diagnostic: latest article time + 24h count + scheduler status.

    Used by the ``NewsHealth`` operations dashboard. Returns gracefully
    even when the scheduler is dead (the dashboard then renders
    ``scheduler_running=false`` and the source rows stay red).

    M22-3 (2026-07-05) also returns ``ai_cleanup_24h`` — the AI
    cleanup breakdown for the last 24 hours. The frontend uses
    ``cleaned_pct`` to decide whether to render the "AI 清理失败率
    过高" warning card. Threshold is configurable via
    ``news_ai_cleanup_alert_pct`` (default ``70.0``).

    M22-4 (2026-07-18) also returns ``workers`` — the health panel for
    the 8 news / sentiment workers so the frontend can render the
    scheduler job grid without a second endpoint.
    """
    now = datetime.now(tz=UTC)

    admin = getattr(current_user, "role", None) == "admin"
    sources = [_source_health_row(db, src) for src in _NEWS_SOURCES]
    if not admin:
        for source in sources:
            if source.get("latest_etl"):
                source["latest_etl"]["error_msg"] = None

    # Scheduler introspection — safe even when the BackgroundScheduler
    # was never started (returns empty list + running=false).
    reading_review = None
    if getattr(current_user, "role", None) == "admin":
        from app.services.news.reading_watch import last

        if recent := last(db):
            reading_review = {k:recent.get(k) for k in ("at","scanned","sample","counts","last_suggestion","quality","archive_counts","batch","exhausted")}
            reading_review["backlog"] = recent.get("backlog", []) + recent.get("feed_backlog", [])
            reading_review["held"] = len(recent.get("held",[]))
            reading_review["affected"] = len(recent.get("affected",[]))
    scheduler_running = is_scheduler_running()
    scheduler_jobs = get_scheduler_jobs()
    news_jobs = [
        j for j in scheduler_jobs if j["id"].startswith("news_")
    ]

    # Worker health rows: any job whose id contains a news/sentiment
    # keyword.  This is intentionally broader than the fixed 8 ids so
    # new crawlers appear automatically.
    worker_jobs = [
        j for j in scheduler_jobs
        if admin and any(k in j["id"] for k in _WORKER_KEYWORDS)
    ]
    workers = [
        _worker_status_row(db, j["id"], j.get("name", j["id"]))
        for j in worker_jobs
    ]
    for worker in workers:
        if worker["name"] == _TRANSLATION_JOB:
            worker["translation_60m"] = _translation_window(db, now)

    # AI-cleanup observability (M22-3). Counts only the rows the
    # scheduler actually reached in the last 24 h
    # (``ai_cleaned_at >= now - 24h``) so a backlog of stale rows
    # does not inflate "cleaned" denominators.
    cutoff_24h = now - timedelta(hours=24)
    ai_counts = db.execute(
        select(
            func.count(NewsArticle.id).label("total"),
            func.sum(
                case((NewsArticle.ai_cleanup_status == "cleaned", 1), else_=0)
            ).label("cleaned"),
            func.sum(
                case((NewsArticle.ai_cleanup_status == "skipped", 1), else_=0)
            ).label("skipped"),
            func.sum(
                case((NewsArticle.ai_cleanup_status == "failed", 1), else_=0)
            ).label("failed"),
        ).where(NewsArticle.ai_cleaned_at >= cutoff_24h)
    ).one()
    ai_total = int(ai_counts.total or 0)
    ai_cleaned = int(ai_counts.cleaned or 0)
    ai_skipped = int(ai_counts.skipped or 0)
    ai_failed = int(ai_counts.failed or 0)
    # ``cleaned_pct`` is the share of *processed* rows (excludes
    # skipped — if the LLM was never configured, the alert would
    # fire even though nothing is actually broken).
    processed = ai_cleaned + ai_failed
    ai_cleaned_pct = round(ai_cleaned / processed * 100, 1) if processed else 0.0

    alert_threshold_pct = float(
        get_settings().news_ai_cleanup_alert_pct
    )
    ai_alert = (
        processed > 0 and ai_cleaned_pct < alert_threshold_pct
    )

    return {
        "as_of": now.isoformat(),
        "scheduler_running": scheduler_running,
        "reading_review": reading_review,
        "scheduler_jobs": news_jobs,
        "scheduler_total_jobs": len(scheduler_jobs),
        "sources": sources,
        "workers": workers,
        "ai_cleanup_24h": {
            "total": ai_total,
            "cleaned": ai_cleaned,
            "skipped": ai_skipped,
            "failed": ai_failed,
            "cleaned_pct": ai_cleaned_pct,
            "alert_threshold_pct": alert_threshold_pct,
            "alert": ai_alert,
        },
    }
@router.get("/retail-sentiment/{symbol}")
def get_retail_sentiment(
    symbol: str,
    window: str = Query("7d", description="Look-back window, e.g. 7d, 30d"),
    db: Session = Depends(get_db),
) -> dict:
    """Aggregated retail-discussion sentiment for a single symbol.

    Computes an importance-weighted sentiment summary from news / social
    articles linked to ``symbol`` in the requested window. Falls back to
    all linked articles when no retail-specific sources (reddit / xueqiu)
    are available. The returned shape matches the frontend
    ``RetailSentiment`` contract.
    """
    try:
        days = int("".join(c for c in window if c.isdigit()) or "7")
    except ValueError:
        days = 7
    days = max(1, min(days, 90))
    since = datetime.now(tz=UTC) - timedelta(days=days)

    # A media headline is not evidence of retail discussion.
    retail_sources = {"reddit", "xueqiu"}

    def _query(sources: set[str] | None) -> Any:
        q = (
            select(NewsArticle)
            .join(NewsArticleSymbol, NewsArticle.id == NewsArticleSymbol.article_id)
            .where(trusted_link(), NewsArticleSymbol.symbol == symbol)
            .where(NewsArticle.published_at >= since, rated(NewsArticle))
        )
        if sources:
            q = q.where(NewsArticle.source.in_(sources))
        return q

    rows = db.execute(_query(retail_sources).order_by(NewsArticle.published_at.desc())).scalars().all()

    if not rows:
        raise HTTPException(status_code=404, detail=f"No sentiment data for {symbol}")

    scores: list[float] = []
    weights: list[float] = []
    bull = bear = neutral = 0
    themes: dict[str, float] = {}
    total_weight = 0.0

    for article in rows:
        weight = float(article.importance or 3)
        score_raw = article.sentiment_score
        if score_raw is not None:
            score = float(score_raw)
            # Normalise to [-1, 1] if stored as -100..100.
            if abs(score) > 1:
                score = score / 100.0
            scores.append(score)
            weights.append(weight)
            total_weight += weight

        label = article.sentiment_label
        if label == "positive" or label == "bullish":
            bull += weight
        elif label == "negative" or label == "bearish":
            bear += weight
        else:
            neutral += weight

        # Aggregate driver keywords as themes.
        drivers = article.sentiment_drivers
        if drivers:
            if isinstance(drivers, list):
                for d in drivers:
                    themes[str(d)] = themes.get(str(d), 0.0) + weight
        elif article.event_category:
            themes[article.event_category] = themes.get(article.event_category, 0.0) + weight

    if total_weight > 0 and scores:
        overall = sum(s * w for s, w in zip(scores, weights, strict=False)) / total_weight
    else:
        overall = 0.0

    sentiment_total = bull + bear + neutral or 1.0
    bull_ratio = bull / sentiment_total
    bear_ratio = bear / sentiment_total

    # Controversy: high when bull and bear are close in size.
    controversy = 1.0 - abs(bull - bear) / (bull + bear) if bull + bear > 0 else 0.0
    controversy = max(0.0, min(1.0, controversy))

    # Top themes by weighted share.
    main_themes = []
    if themes:
        theme_total = sum(themes.values()) or 1.0
        sorted_themes = sorted(themes.items(), key=lambda x: x[1], reverse=True)
        main_themes = [
            {"theme": t, "percentage": round(w / theme_total * 100, 1)}
            for t, w in sorted_themes[:5]
        ]

    # Simple summary string; no LLM required for v1.
    label_text = "看多" if overall > 0.15 else "看空" if overall < -0.15 else "中性"
    summary = (
        f"最近 {days} 天 {symbol} 散户情绪{label_text}。"
        f"共 {len(rows)} 条讨论，多空比 {bull_ratio:.0%}:{bear_ratio:.0%}。"
    )
    if main_themes:
        summary += f"主要话题: {', '.join(t['theme'] for t in main_themes[:3])}。"

    return {
        "symbol": symbol,
        "overall": round(overall, 4),
        "bull_bear_ratio": {
            "bull": round(bull_ratio, 4),
            "bear": round(bear_ratio, 4),
        },
        "main_themes": main_themes,
        "controversy": round(controversy, 4),
        "summary": summary,
        "window": f"{days}d",
        "article_count": len(rows),
    }


_EVENT_TONE = {
    "positive": "bullish",
    "bullish": "bullish",
    "negative": "bearish",
    "bearish": "bearish",
    "neutral": "neutral",
}


@router.get("/event-signals")
def event_signals(
    days: int = Query(7, ge=1, le=30),
    market: str | None = Query(None, description="News market or discovery desk"),
    category: list[str] | None = Query(None, description="Repeatable event category"),
    event_category: list[str] | None = Query(None, description="Alias used by the news feed"),
    importance_min: int = Query(3, ge=1, le=5, description="Minimum importance, floor 3"),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Recent classified articles. Direction is text sentiment, not a trading signal.

    Keep the legacy strength scale (importance times 20) independent of sentiment.
    Never infer neutral sentiment from an absent or unrecognized label.
    """
    # published_at stores UTC without a timezone, regardless of the DB session timezone.
    now = datetime.now(UTC).replace(tzinfo=None)
    article = NewsArticle
    # Keep long bodies and embeddings out of this frequently refreshed list.
    stmt = select(
        article.id,
        article.title,
        article.title_zh,
        article.source,
        article.url,
        article.market,
        article.event_category,
        article.importance,
        article.sentiment_score,
        article.sentiment_label,
        article.published_at,
        article.summary,
        case((bound(article, "summary_input_sha256"), article.summary_zh)).label("summary_zh"),
    ).where(
        rated(article),
        article.event_category.isnot(None),
        article.event_category != "",
        article.importance.between(max(3, importance_min), 5),
        article.published_at.between(now - timedelta(days=days), now),
    )
    stmt = _filter_market(stmt, market)
    cats = {c.strip() for c in (category or []) + (event_category or []) if c.strip()}
    if cats:
        stmt = stmt.where(article.event_category.in_(sorted(cats)))

    page = db.execute(
        stmt.order_by(article.published_at.desc(), article.id.desc()).limit(limit + 1)
    ).all()
    rows = page[:limit]

    # Hydrate linked symbols.
    article_ids = [row.id for row in rows]
    symbols_by_article: dict[int, list[dict[str, Any]]] = {}
    if article_ids:
        symbol_rows = db.execute(
            select(
                NewsArticleSymbol.article_id,
                NewsArticleSymbol.symbol,
                NewsArticleSymbol.name,
                NewsArticleSymbol.name_zh,
            ).where(trusted_link(), NewsArticleSymbol.article_id.in_(article_ids))
        ).all()
        for article_id, symbol, name, name_zh in symbol_rows:
            symbols_by_article.setdefault(article_id, []).append(
                {"symbol": symbol, "name": name, "name_zh": name_zh}
            )

    items: list[dict[str, Any]] = []
    for article in rows:
        direction = _EVENT_TONE.get((article.sentiment_label or "").strip().lower(), "unknown")
        link_only = article.source in LINK_ONLY_SOURCES
        items.append(
            {
                "id": article.id,
                "title": article.title,
                "title_zh": article.title_zh,
                "source": article.source,
                "url": article.url,
                "market": article.market,
                "event_category": article.event_category,
                "importance": article.importance,
                "sentiment_score": article.sentiment_score,
                "sentiment_label": article.sentiment_label,
                "published_at": _iso_utc(article.published_at),
                "link_only": link_only,
                "summary": None if link_only else article.summary,
                "summary_zh": usable_summary(
                    article.summary_zh, source=article.source, title=article.title,
                    title_zh=article.title_zh,
                ),
                "symbols": symbols_by_article.get(article.id, []),
                "signal_direction": direction,
                "signal_strength": article.importance * 20,
            }
        )

    return {"items": items, "has_more": len(page) > limit, "as_of": _iso_utc(now)}


@router.get("/{article_id}")
def get_article(article_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)) -> dict:
    """Return a single article plus its linked symbols.

    Prefer current instrument names over cached labels.
    """
    article = db.get(NewsArticle, article_id)
    if article is None:
        raise HTTPException(status_code=404, detail=f"article {article_id} not found")

    result = _page_items(db, [article], compact=False)[0]
    restricted = bool(translation_restriction(article))
    result["translation_restricted"] = restricted
    result["can_translate"] = not (restricted or result["link_only"]) and (
        not trial.enabled() or trial.owner(current_user)
    )
    return result


@router.post("/{article_id}/fetch-content")
def fetch_article_content(
    article_id: int,
    db: Session = Depends(get_db),
) -> dict:
    """Read a persisted article body or attempt extraction via the configured tiers.

    Returns ``{success, content, cached, error}``. On failure the
    caller (the frontend detail page) should fall back to ``body`` /
    ``summary`` already present on the article.

    Requires auth (``get_current_user`` is wired by the router-level
    ``dependencies``). Triggers a real network call — see
    :class:`app.services.news.content_fetcher.ContentFetcher`.
    """
    article = db.get(NewsArticle, article_id)
    if article is None:
        raise HTTPException(status_code=404, detail=f"article {article_id} not found")

    if article.source in LINK_ONLY_SOURCES:
        raise HTTPException(status_code=409, detail="仅收录标题与出处，请到来源网站阅读。")
    from app.services.news.wire_line import single_dispatch

    if single_dispatch(article):
        return {"success": True, "cached": True, "content": article.title, "error": None}
    fetcher = ContentFetcher(db)
    result = fetcher.fetch(article_id)

    # The extractor can return a cached marker or a local result even
    # after its commit failed. Only expose text that the reader and the
    # translation service can load on a subsequent request.
    stored = db.get(NewsArticle, article_id, populate_existing=True)
    if stored is None:
        raise HTTPException(status_code=404, detail="Article not found")
    if stored.source in LINK_ONLY_SOURCES:
        raise HTTPException(status_code=409, detail="仅收录标题与出处，请到来源网站阅读。")
    if (
        not result.success
        or stored.ai_cleanup_status == "failed"
        or not (stored.full_content or "").strip()
        or stored.full_content != result.content
    ):
        return {
            "success": False,
            "cached": False,
            "content": stored.body or stored.summary,
            "error": "暂未取得可读正文",
        }

    return {
        "success": True,
        "cached": result.cached,
        "content": stored.full_content,
        "full_content_fetched_at": _iso_utc(stored.full_content_fetched_at),
        "ai_cleanup_status": stored.ai_cleanup_status,
        "error": None,
    }


# ---------------------------------------------------------------------------
# Translation (en → zh, LLM: MiniMax default / DeepSeek legacy)
# ---------------------------------------------------------------------------


@router.post("/{article_id}/translate")
def translate_article(
    article_id: int,
    target_language: str = Query(
        "zh", description="Target language code (only 'zh' is supported in v1)"
    ),
    db: Session = Depends(get_db),
    current_user: UserResponse = Depends(get_current_user),
) -> dict:
    """Translate available non-Chinese text, refreshing an outdated excerpt on request.

    Mirrors the ``/research-reports/{id}/summarize`` flow:

    * Per-user daily counter in Redis (24h TTL, fail-open if Redis is
      down) capped at ``news_translate_daily_limit``.
    * A per-article Redis lock serializes concurrent translate calls so two
      users clicking the button at the same time don't both hit the LLM.
    * The translation is persisted on ``news_article.translated_zh`` so
      a second call is a cache hit (no LLM cost, no rate-limit burn).

    Returns ``{translation, cached, tokens_used, generated_at,
    source_language, target_language}``. Errors:

    * 404 — article not found
    * 400 — Chinese article, empty text, or unsupported target
    * 429 — daily limit exceeded
    * 409 — link-only source, concurrent request, or changed source text
    * 502 — LLM provider call failed (no key, timeout, 5xx…)
    """
    article = db.get(NewsArticle, article_id)
    if article is not None and article.source in LINK_ONLY_SOURCES:
        raise HTTPException(status_code=409, detail="仅收录标题与出处，请到来源网站阅读。")
    # Per-user daily counter. Keyed by user + ISO date so it rolls
    # over at midnight UTC. Redis-down → fail-open (logged + skip).
    if trial.enabled() and not trial.owner(current_user):
        raise HTTPException(status_code=503, detail="翻译暂未开放，仍可阅读原文。")
    with redis_lock(f"news_translate:{article_id}", expire_seconds=300) as acquired:
        if not acquired:
            raise HTTPException(
                status_code=409,
                detail="该文章正在翻译中，请稍后再试",
            )
        # A scheduled translation may have completed after our first lookup.
        article = db.get(NewsArticle, article_id, populate_existing=True)
        if article is None:
            raise HTTPException(status_code=404, detail="Article not found")
        if article.source in LINK_ONLY_SOURCES:
            raise HTTPException(status_code=409, detail="仅收录标题与出处，请到来源网站阅读。")
        cached = cached_translation(article, target_language)
        if cached is not None:
            return cached
        if translation_restriction(article):
            raise HTTPException(status_code=409, detail="来源声明限制 AI 使用，无法生成译文。")
        daily_limit = get_settings().news_translate_daily_limit
        today = date.today().isoformat()
        counter_key = f"news_translate_user:{current_user.id}:{today}"
        try:
            redis_client = get_redis_client()
            current = redis_client.incr(counter_key)
            if current == 1:
                redis_client.expire(counter_key, 86400)
            if current > daily_limit:
                raise HTTPException(
                    status_code=429,
                    detail=(
                        f"今日翻译次数已达上限（{daily_limit} 次），"
                        "明天 0 点重置"
                    ),
                )
        except redis.RedisError as exc:
            logger.warning("news_translate rate-limit unavailable (Redis error): %s", exc)
        except HTTPException:
            raise

        service = NewsTranslationService(db)
        try:
            with trial.scope(current_user, "translate"):
                result = service.translate(
                    article_id, target_language=target_language, allow_summary=True
                )
        except TranslationChangedError as exc:
            raise HTTPException(status_code=409, detail="来源或译文已更新，请刷新后核对。") from exc
        except ValueError as exc:
            msg = str(exc)
            if "not found" in msg:
                raise HTTPException(status_code=404, detail=msg)
            # Language / empty-body / unsupported target — all client errors.
            raise HTTPException(status_code=400, detail=msg)
        except RuntimeError as exc:
            # Never relay upstream details in the personal trial.
            if trial.enabled():
                raise HTTPException(status_code=503, detail="暂时无法生成译文，请稍后再试。") from exc
            raise HTTPException(status_code=502, detail=str(exc))
        return result




