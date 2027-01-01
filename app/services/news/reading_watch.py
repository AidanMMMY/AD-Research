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
from app.services.news import acceptance, source_backlog
from app.services.news._model_loader import NewsArticle as A

JOB = "news_reading_review"
LIMIT = 5000
BATCH = 200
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


def inspect_rows(db, previous):
    """Single writer. Skip locked articles, never copy raw input to task history."""
    public = db.scalars(
        select(AgentForumTopic.source)
        .where(AgentForumTopic.shared.is_(True))
        .order_by(AgentForumTopic.updated.desc())
        .limit(24)
    ).all()
    refs = {r["id"] for src in public for r in src.get("refs", []) if type(r.get("id")) is int}
    before = previous.get("before")
    scanned = previous.get("scanned", 0)
    stmt = select(A.id).order_by(A.id.desc())
    latest = list(db.scalars(stmt.limit(200)))
    if not latest:
        return {"scanned": scanned, "before": before, "sample": 0, "held": []}
    archive = []
    if scanned < LIMIT:
        archive = list(
            db.scalars(
                stmt.where(A.id < (before if before is not None else latest[-1])).limit(
                    min(BATCH, LIMIT - scanned)
                )
            )
        )
    ids = set(latest) | refs | set(archive)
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
            if not meta.get("reading_hold") and len(held) < 12:
                held.append((row.id, code))
        elif code in REASONS:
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
            meta = row.engagement or {}
            if not isinstance(meta, dict) or meta.get("reading_hold"):
                continue
            code = acceptance.classify(row)
            if code != pending[row.id] or code not in acceptance.HELD:
                continue
            row.engagement = {**meta, "reading_hold": code, "reading_review": acceptance.VERSION}
            changed.append(row.id)
    checked_at = datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds")
    return {
        **source_backlog.snapshot(records, previous, checked_at),
        "version": acceptance.VERSION,
        "scanned": scanned + len(archive),
        "before": archive[-1] if archive else before,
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
