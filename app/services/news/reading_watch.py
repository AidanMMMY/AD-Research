"""Small ECS audit batches. Raw articles, reports, scores and forum posts stay intact."""

import json
import os
from collections import Counter, defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.orm import load_only

from app.core.database import SessionLocal
from app.core.etl_log_helper import record_etl
from app.core.redis_client import redis_lock
from app.models.agent_forum import ForumTopic as AgentForumTopic
from app.models.etl import ETLLog
from app.services.llm import trial
from app.services.news import acceptance, reading_evidence, source_backlog
from app.services.news._model_loader import NewsArticle as A

JOB = "news_reading_review"
RECENT = 200
BATCH = 400
WRITE_LIMIT = 12
REASONS = {"empty_extraction", "thin_or_junk"}
HINTS = {
    "render": "检查动态渲染",
    "parser": "复核正文选择器",
    "upstream": "核对来源响应",
    "unknown": "证据不足，人工复核",
}


def last(db):
    row = db.scalar(
        select(ETLLog.extra_data)
        .where(ETLLog.job_name == JOB, ETLLog.status == "success", ETLLog.end_time.is_not(None))
        .order_by(ETLLog.id.desc())
        .limit(1)
    )
    return (row or {}).get("per_source") or {}


def _metrics(rows, previous, at):
    """Compare recent intake samples only. Archive/old forum references never enter the trend."""
    from app.services.news.translation_service import cached_translation, is_chinese_language

    def blank():
        return {"seen": 0, "articles": 0, "briefs": 0, "leads": 0, "foreign": 0, "translated": 0}

    groups = defaultdict(blank)
    reasons = defaultdict(Counter)
    for row in rows:
        if row.duplicate_of is not None:
            continue
        stats = groups[row.source]
        stats["seen"] += 1
        why = reading_evidence.reason(row)
        if why in ("wire_line", "publisher_flash") or (
            not why and acceptance.classify(row) == "flash"
        ):
            stats["briefs"] += 1
        elif why:
            stats["leads"] += 1
            reasons[row.source][why] += 1
        else:
            stats["articles"] += 1
            if row.language and not is_chinese_language(row.language):
                stats["foreign"] += 1
                if cached_translation(row, "zh"):
                    stats["translated"] += 1
    totals = blank()
    for group in groups.values():
        for key in totals:
            totals[key] += group[key]
    prior = previous.get("quality") or {}
    old = {item["source"]: item for item in prior.get("sources", [])}
    sources = []
    for name, values in sorted(groups.items(), key=lambda pair: (-pair[1]["seen"], pair[0])):
        reason = reasons[name].most_common(1)
        sources.append(
            {
                "source": name,
                **values,
                "reason": reason[0][0] if reason else None,
                "reason_count": reason[0][1] if reason else 0,
                "prior": {k: old[name][k] for k in totals} if name in old else None,
            }
        )
    return {"sources": sources, "trend": [{"at": at, **totals}, *prior.get("trend", [])[:5]]}


def _archive(db, stmt, latest, previous):
    # Continue the original descending cursor, including runs stopped by the old 5k cap.
    high = previous.get("high") or latest[-1]
    floor = previous.get("floor")
    before = previous.get("before") or high
    if previous.get("exhausted"):
        floor, high = high, max(high, latest[-1])
        before = high
    query = stmt.where(A.id < before)
    if floor is not None:
        query = query.where(A.id >= floor)
    paused = len(previous.get("retry_holds", [])) >= WRITE_LIMIT
    archive = [] if paused else list(db.scalars(query.limit(BATCH)))
    return archive, {
        "high": high,
        "floor": floor,
        "before": archive[-1] if archive else before,
        "exhausted": not paused and len(archive) < BATCH,
        "batch": len(archive),
        "scanned": previous.get("scanned", 0) + len(archive),
    }


def inspect_rows(db, previous):
    """Single writer. Skip locked articles, never copy raw input to task history."""
    public = db.scalars(
        select(AgentForumTopic.source)
        .where(AgentForumTopic.shared.is_(True))
        .order_by(AgentForumTopic.updated.desc())
        .limit(24)
    ).all()
    refs = {r["id"] for src in public for r in src.get("refs", []) if type(r.get("id")) is int}
    stmt = select(A.id).order_by(A.id.desc())
    latest = list(db.scalars(stmt.limit(RECENT)))
    if not latest:
        return {**previous, "sample": 0, "held": [], "at": None}
    archive, cursor = _archive(db, stmt, latest, previous)
    retries = previous.get("retry_holds", [])
    ids = set(latest) | refs | set(archive) | set(retries)
    recent_ids = set(latest)
    archive_ids = set(archive)
    historical = Counter()
    records = db.scalars(
        select(A)
        .options(
            load_only(
                A.id,
                A.source,
                A.source_id,
                A.published_at,
                A.engagement,
                A.title,
                A.body,
                A.summary,
                A.url,
                A.full_content,
                A.full_content_fetched_at,
                A.ai_cleanup_status,
                A.importance,
                A.language,
                A.translation_generated_at,
                A.summary_zh,
                A.translated_zh,
                A.duplicate_of,
            )
        )
        .where(A.id.in_(ids))
        .order_by(A.id)
    ).all()
    counts = Counter()
    totals = Counter()
    failures = defaultdict(Counter)
    held = []
    affected = []
    unresolved = defaultdict(list)
    for row in records:
        meta = row.engagement if isinstance(row.engagement, dict) else {}
        receipt = meta.get("reading_check")
        receipt = receipt if isinstance(receipt, dict) else {}
        code = acceptance.classify(row)
        if not row.full_content and receipt.get("last_failure"):
            code = receipt["last_failure"]
        if row.duplicate_of is not None:
            code = "duplicate"
        if row.id in archive_ids:
            historical[reading_evidence.reason(row) or code] += 1
        counts[code] += 1
        totals[row.source] += 1
        if code in {"page", "source_text", "flash", "wire_line", "duplicate", "link_only"}:
            continue
        failures[row.source][code] += 1
        if code in acceptance.HELD:
            if row.id in refs or row.importance or row.summary_zh or row.translated_zh:
                affected.append(
                    {
                        "id": row.id,
                        "forum_ref": row.id in refs,
                        "rated": bool(row.importance),
                        "summary": bool(row.summary_zh),
                        "translation": bool(row.translated_zh),
                    }
                )
            if not meta.get("reading_hold"):
                held.append((row.id, code))
        elif code in REASONS and row.id in recent_ids:
            info = receipt.get("signals") or {}
            if (
                info.get("origin") == "origin_html"
                and info.get("http") == 200
                and not info.get("marker")
            ):
                unresolved[row.source].append(
                    [int(info.get(k, 0)) for k in ("scripts", "visible_chars", "paragraphs")]
                )
    changed = []
    # Carry over deferred archive negatives and rotate locked rows to the back.
    candidates = dict(held)
    queue = list(dict.fromkeys([k for k in retries if k in candidates] + list(candidates)))
    held = [(k, candidates[k]) for k in queue[:WRITE_LIMIT]]
    deferred = queue[WRITE_LIMIT:]
    if held:
        # Re-read only high-confidence negatives under row locks. No network calls in transaction.
        locked = db.scalars(
            select(A)
            .where(A.id.in_([k for k, _ in held]))
            .order_by(A.id)
            .execution_options(populate_existing=True)
            .with_for_update(skip_locked=True)
        )
        pending = dict(held)
        for row in locked:
            expected = pending.pop(row.id)
            meta = row.engagement or {}
            if not isinstance(meta, dict) or meta.get("reading_hold"):
                continue
            code = acceptance.classify(row)
            if code != expected or code not in acceptance.HELD:
                continue
            row.engagement = {**meta, "reading_hold": code, "reading_review": acceptance.VERSION}
            changed.append(row.id)
        deferred.extend(pending)
    checked_at = datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds")
    return {
        **source_backlog.snapshot(records, previous, checked_at),
        "version": acceptance.VERSION,
        **cursor,
        "retry_holds": [k for k in deferred if k in archive_ids or k in retries],
        "archive_counts": dict(historical),
        "quality": _metrics((r for r in records if r.id in recent_ids), previous, checked_at),
        "sample": len(records),
        "counts": dict(counts),
        "sources": dict(failures),
        "totals": dict(totals),
        "held": changed,
        "affected": affected,
        "refs": len(refs),
        "at": checked_at,
        "pending": dict(unresolved),
    }


def suggest(groups):
    """One daily advisory vote on a repeated ambiguous HTML failure. Never a source rule."""
    eligible = [(name, values) for name, values in groups.items() if len(values) >= 3]
    if not eligible or not trial.workflows() or trial.uses_ark():
        return {"state": "no_review"}
    source, items = max(eligible, key=lambda pair: len(pair[1]))
    day = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    try:
        from app.services.llm.minimax_provider import MiniMaxProvider

        with trial.scheduled("reading_diagnosis") as ready:
            if not ready:
                return {"state": "deferred"}
            provider = MiniMaxProvider()
            if not provider.is_available or provider.model != "MiniMax-M3.1-Flash":
                return {"state": "unavailable"}
            if not trial.get_redis_client().set(
                "news:reading:vote:" + day, "1", ex=172800, nx=True
            ):
                return {"state": "already_attempted"}
            answer = provider.complete(
                json.dumps(items[:8]),
                system=(
                    "同源公开页面返回200，但未提取到可用正文。每行只有脚本数、可见字数、段落数。"
                    "选择下一步最值得核查的方向。仅答一个英文单词 render（动态渲染）、parser（解析）、"
                    "upstream（来源响应）或 unknown（无法判断）。不要臆测页面内容。"
                ),
                max_tokens=256,
                temperature=0,
            )
            code = answer.strip().lower()
            if code not in HINTS:
                return {"state": "invalid"}
            return {
                "state": "suggested",
                "source": source,
                "samples": min(len(items), 8),
                "hint": HINTS[code],
                "model": provider.model,
            }
    except Exception:
        return {"state": "unavailable"}


@record_etl(JOB)
def run():
    if os.getenv("NEWS_READING_WATCH") != "1":
        return {"skipped": True, "skip_reason": "disabled"}
    with redis_lock(JOB, expire_seconds=300) as acquired:
        if not acquired:
            return {"skipped": True, "skip_reason": "busy"}
        with SessionLocal() as db:
            db.execute(text("SET LOCAL statement_timeout='5s'"))
            db.execute(text("SET LOCAL lock_timeout='1s'"))
            prev = last(db)
            result = inspect_rows(db, prev)
            if result.get("at"):
                source_backlog.feed_failures(db, prev, result)
            db.commit()
        review = suggest(result.pop("pending", {}))
        if review.get("state") == "suggested":
            result["last_suggestion"] = {**review, "at": result["at"]}
        elif prev.get("last_suggestion"):
            result["last_suggestion"] = prev["last_suggestion"]
        result["review"] = review
        return {"written": len(result["held"]), "per_source": result}
