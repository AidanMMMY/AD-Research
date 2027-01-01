"""Read-only, bounded review of arrivals vs writes, never whole articles.

Run python -m scripts.audit_reading_window START END (offset-aware ISO times).
Publication scope is always the trailing 24h ending at END. Mutable text flags
reflect the *current* snapshot, never a reconstruction of an older edition.
"""

import argparse
import json
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text

_SQL = """
WITH recent AS (
 SELECT n.source,n.language,m.content_type,n.fetched_at,n.full_content_fetched_at AS ft,
 n.translation_generated_at AS tt,n.sentiment_processed_at AS rt,n.importance,
 n.engagement->>'feed_text_kind' AS kind,
 btrim(n.title) AS headline,
 CASE WHEN n.ai_cleanup_status IS DISTINCT FROM 'failed'
      THEN nullif(btrim(n.full_content),'') END AS body_field,
 coalesce(nullif(nullif(btrim(n.body),''),btrim(n.title)),
          nullif(nullif(btrim(n.summary),''),btrim(n.title))) AS intro,
 nullif(btrim(n.title_zh),'') IS NOT NULL AS title_cache,
 nullif(btrim(n.translated_zh),'') IS NOT NULL AS text_cache
 FROM news_article n LEFT JOIN news_source_meta m ON m.source=n.source
 WHERE n.duplicate_of IS NULL AND n.published_at >= :day AND n.published_at < :until
 AND n.fetched_at < :until AND (n.fetched_at >= :since OR n.full_content_fetched_at >= :since
 OR n.translation_generated_at >= :since OR n.sentiment_processed_at >= :since)
)
SELECT source,language,content_type,kind,fetched_at,ft,tt,rt,importance,title_cache,text_cache,
 body_field IS NOT NULL AS has_field, intro IS NOT NULL AS has_intro,
 body_field=headline AS echo, body_field=intro AS same,
 length(body_field)<length(intro) AND starts_with(intro,body_field) AS prefix_only,
 length(body_field)>length(intro) AS longer, length(body_field)>=200 AS substantial
FROM recent
"""

_TRANSLATION = (
    "first_numeric_rejected",
    "first_titles",
    "first_bodies",
    "format_saved",
    "spacing_saved",
    "layout_saved",
    "split_requested",
    "split_saved",
    "split_incomplete",
    "split_overflow",
    "format_input",
    "restricted_rows",
    "restricted_bodies",
    "multi_repair_saved",
    "full_field_requested",
    "source_body_requested",
    "excerpt_requested",
    "full_field_number_errors",
    "source_body_number_errors",
    "excerpt_number_errors",
    "body_markup_errors",
    "calendar_saved",
    "calendar_candidates",
    "calendar_conflicts",
    "calendar_repair_saved",
    "paragraph_saved",
    "defer_alignment",
    "defer_multiple",
    "defer_other_rule",
    "defer_size",
    "defer_window",
    "defer_provider",
    "defer_budget",
    "defer_repeat",
    "guard_empty",
    "guard_numbers",
    "guard_strict",
    "guard_reassembly",
    "guard_other",
    "numeric_added",
    "numeric_missing",
    "numeric_changed",
    "numeric_literal",
    "numeric_malformed",
    "semantic_saved",
    "repair_requested",
    "repair_segments",
    "multi_repair_requested",
    "multi_repair_validated",
    "calendar_segments_kept",
    "repair_calls",
    "repair_saved",
    "repair_failed",
    "verify_requested",
    "verify_calls",
    "verify_failed",
    "verify_pass",
    "verify_veto",
    "verify_saved",
    "recovery_deferred",
    "recovery_guarded",
    "recovery_titles",
    "recovery_bodies",
    "titles_requested",
    "bodies_requested",
    "titles",
    "bodies",
    "full_field_written",
    "source_body_written",
    "longer_feed_written",
    "excerpt_written",
    "stale_refreshed",
    "fields_missing",
    "fields_rejected",
    "fields_unapplied",
    "rejected_numbers",
    "rejected_markup",
    "rejected_script",
    "rejected_no_chinese",
    "title_number_errors",
    "body_number_errors",
    "protected_fields",
    "wrapper_number_errors",
    "token_number_errors",
    "padded_number_writes",
    "partial_wrapper_writes",
    "invalid_response",
)
_RETRIEVAL = (
    "processed",
    "stored",
    "origin_denied",
    "origin_limited",
    "origin_challenge",
    "origin_network",
    "origin_http_error",
    "origin_empty",
    "origin_html",
    "local_empty",
    "local_short_or_junk",
    "local_stored",
    "local_stored_with_dateline",
    "body_probe_candidate",
    "body_probe_absent",
    "body_probe_restricted",
    "body_probe_skipped",
    "body_probe_unusable",
    "body_probe_mismatch",
    "body_probe_error",
    "deferred_retry",
    "deferred_host",
    "deferred_pause",
)


def _safe(key):
    return key if isinstance(key, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,50}", key) else "unknown"


def summarize(rows, since, until, links, desks):
    groups = defaultdict(Counter)
    for row in rows:
        source = _safe(row.source)
        lang = (row.language or "").strip().lower()
        if not re.fullmatch("[a-z]{2,3}(-[a-z]{2,4})?", lang):
            lang = "und"
        index = source in links
        kind = row.content_type if row.content_type in ("deep", "edu") else "ordinary"
        buckets = ["index"] if index else ["read", kind]
        buckets += [("index_lang:" if index else "lang:") + lang, "source:" + source]
        if source in desks:
            buckets.append("desk:" + desks[source])
        flags = []
        candidate = row.has_field and not (row.echo or row.prefix_only)
        if since <= row.fetched_at < until:
            flags.append("new")
            if row.title_cache:
                flags.append("title_cache")
            if not index:
                if row.has_field:
                    flags.append("field")
                if candidate:
                    flags.append("candidate")
                    if row.same:
                        flags.append("same")
                    if row.substantial and not row.same:
                        flags.append("distinct_200")
                    if row.longer:
                        flags.append("longer")
                else:
                    flags.append("intro_only" if row.has_intro else "no_material")
                if row.kind in ("feed_summary", "feed_summary_recovered"):
                    flags.append("feed_summary")
                    if row.has_field and not row.ft:
                        flags.append("summary_undated_field")
                if row.text_cache:
                    flags.append("text_cache")
                    if candidate and row.ft and row.tt and row.ft > row.tt:
                        flags.append("stale")
        if row.ft and since <= row.ft < until and candidate:
            flags.append("field_dated_in_window")
        if row.tt and since <= row.tt < until and row.text_cache:
            flags.append("text_written")
        if row.rt and since <= row.rt < until:
            if row.importance in range(1, 6):
                flags.append("rated")
                if row.fetched_at >= since:
                    flags.append("rated_new")
                if candidate and row.ft:
                    flags.append("field_after_rating" if row.ft > row.rt else "field_by_rating")
            else:
                flags.append("rating_incomplete")
        if flags:
            for name in buckets:
                groups[name].update(flags)
    return dict(groups)


def _counts(data, keys):
    if not isinstance(data, dict):
        return {}
    selected = {k: data[k] for k in keys if type(data.get(k)) is int and data[k] >= 0}
    # Older deployments omitted these counters. Only include their corresponding
    # denominators in batches which actually emitted the subset metric.
    for subset, parents in (
        ("longer_feed_written", ("source_body_written",)),
        ("local_stored_with_dateline", ("local_stored",)),
        ("partial_wrapper_writes", ("titles", "bodies")),
    ):
        if subset not in selected:
            continue
        if not all(k in selected for k in parents):
            del selected[subset]
            continue
        total = sum(selected[k] for k in parents)
        if selected[subset] > total:
            del selected[subset]
            continue
        selected[subset + "_batches"] = 1
        selected[subset + "_denominator"] = total
    return selected


def _body_window(batch):
    """Keep old written-only counters out of per-tier write rates."""
    tiers = ("full_field", "source_body", "excerpt")
    try:
        rows = {
            t: tuple(batch[t + "_" + metric] for metric in ("requested", "written", "number_errors"))
            for t in tiers
        }
        if any(written + failed > requested for requested, written, failed in rows.values()):
            return {}
        expected = (batch["bodies_requested"], batch["bodies"], batch["body_number_errors"])
        if tuple(map(sum, zip(*rows.values(), strict=True))) != expected:
            return {}
    except KeyError:
        return {}
    return {
        "batches": 1,
        **{t + "_" + metric: batch[t + "_" + metric] for t in tiers
           for metric in ("requested", "written", "number_errors")},
    }


def _numeric_overlap(batch):
    """Bound the intersection per batch. Never infer the reason from the bound."""
    try:
        n = batch["titles_requested"] + batch["bodies_requested"]
        p = batch["protected_fields"]
        r = batch["title_number_errors"] + batch["body_number_errors"]
    except KeyError:
        return {}
    if max(p, r) > n or batch.get("rejected_numbers", r) != r:
        return {}
    return {
        "numeric_batches": 1,
        "numeric_error_batches": int(r > 0),
        "numeric_protected_min": max(0, r - (n - p)),
        "numeric_protected_max": min(p, r),
    }


def _lookahead(data):
    """Keep old and unpaced runs out of both sides of the extra-window yield."""
    keys = ("candidates_seen", "candidates_selected", "selected_beyond_first",
            "stored_beyond_first", "processed", "stored")
    values = _counts(data, keys)
    if len(values) != len(keys):
        return {}
    seen, selected, extra, written, processed, stored = (values[k] for k in keys)
    if not (written <= extra <= selected <= seen and written <= stored <= processed <= selected):
        return {}
    if stored - written > selected - extra:
        return {}
    return {
        "batches": 1, "scanned": seen, "selected": selected, "processed": processed,
        "selected_first": selected - extra, "stored_first": stored - written,
        "selected_beyond_first": extra, "stored_beyond_first": written,
    }


def jobs(rows, end):
    results = defaultdict(Counter)
    for name, stop, data in rows:
        tag = "retrieval" if name == "news_full_content_10m" else "translation"
        if not stop or stop > end:
            results[tag]["unfinished"] += 1
            continue
        data = data if isinstance(data, dict) else {}
        detail = data.get("per_source")
        detail = detail if isinstance(detail, dict) else {}
        if tag == "retrieval":
            selected = _counts(detail.get("scheduled"), _RETRIEVAL)
            window = _lookahead(detail.get("scheduled"))
            if window:
                results["retrieval_windows"].update(window)
            sources = detail.get("article_sources")
            if isinstance(sources, dict):
                for source, metrics in sources.items():
                    results["origin:" + _safe(source)].update(_counts(metrics, _RETRIEVAL))
        else:
            selected = _counts(data, _TRANSLATION)
            results[tag].update(_numeric_overlap(selected))
            if window := _body_window(selected):
                results["translation_body_windows"].update(window)
        results[tag]["with_metrics" if selected else "no_metrics"] += 1
        results[tag].update(selected)
    return dict(results)


def bounds(start, end):
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("Explicit timezone required")
    start, end = start.astimezone(UTC), end.astimezone(UTC)
    if not timedelta(0) < end - start <= timedelta(hours=24):
        raise ValueError("Window must be positive and no longer than 24 hours")
    return start, end


def gateway_counts(cache, prefix, start, end):
    """Independent clocks. Never join gateway events to writes by array position."""
    start, end = bounds(start, end)
    result = defaultdict(Counter)
    for key in ("events", "outputs", "rating_ticks"):
        rows = cache.lrange(prefix + key, 0, 399)
        if len(rows) == 400:
            result["at_read_limit"][key] = 1
        for raw in rows:
            try:
                data = json.loads(raw)
            except (ValueError, TypeError):
                continue
            if not isinstance(data, dict) or type(data.get("at")) is not int:
                continue
            if not start.timestamp() <= data["at"] < end.timestamp():
                continue
            if key == "rating_ticks":
                label = data.get("outcome")
                known = (
                    "generation_busy",
                    "subscription_cooldown",
                    "rating_lock",
                    "no_claim",
                    "written",
                    "unwritten",
                    "error",
                )
                result[key][label if label in known else "other"] += 1
                continue
            kind = data.get("kind")
            if kind not in ("rating", "news_translate"):
                continue
            if key == "outputs":
                result[kind].update(_counts(data, ("selected", "saved", "cached")))
            else:
                result[kind]["requests"] += 1
                if data.get("http") in (200, 429):
                    result[kind]["http_" + str(data["http"])] += 1
    return dict(result)


def audit(db, start, end):
    from app.services.news.world_feeds import FIELD_FEEDS, LINK_ONLY_SOURCES

    start, end = bounds(start, end)
    since, until = start.replace(tzinfo=None), end.replace(tzinfo=None)
    desks = {"global_" + row[0]: row[5] for row in FIELD_FEEDS}
    rows = db.execute(
        text(_SQL), {"day": until - timedelta(days=1), "since": since, "until": until}
    )
    counts = summarize(rows, since, until, LINK_ONLY_SOURCES, desks)
    logs = db.execute(
        text(
            """
        SELECT job_name,end_time,extra_data FROM etl_log WHERE
        job_name IN ('news_full_content_10m','news_translate_multilingual_1m')
        AND start_time>=:start AND start_time<:end
    """
        ),
        {"start": start, "end": end},
    )
    scheduled = jobs(logs, end)
    day = end.astimezone(ZoneInfo("Asia/Shanghai")).date()
    reports = db.execute(
        text(
            """
        SELECT source,publish_date,count(*) AS records,
        count(nullif(btrim(summary),'')) AS guides,count(nullif(btrim(pdf_url),'')) AS links,
        count(*) FILTER (WHERE created_at<:cutoff AND fetched_at<:cutoff) AS possible,
        count(*) FILTER (WHERE EXISTS (SELECT 1 FROM research_report_copies c
            WHERE c.report_id=r.id AND revoked_at IS NULL)) AS with_active_copy
        FROM research_reports r WHERE publish_date BETWEEN :previous AND :day
        AND created_at<:end GROUP BY source,publish_date ORDER BY 1,2
    """
        ),
        {
            "day": day,
            "previous": day - timedelta(days=1),
            "end": end,
            "cutoff": datetime(
                day.year, day.month, day.day, 6, 30, tzinfo=ZoneInfo("Asia/Shanghai")
            ),
        },
    )
    return {
        "from_utc": start.isoformat(),
        "until_utc": end.isoformat(),
        "observed_utc": datetime.now(UTC).isoformat(),
        "counts": counts,
        "scheduled": scheduled,
        "reports": [
            {**r, "source": _safe(r.source), "publish_date": str(r.publish_date)}
            for r in reports.mappings()
        ],
    }


if __name__ == "__main__":
    from app.core.database import SessionLocal

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("start", type=datetime.fromisoformat)
    parser.add_argument("end", type=datetime.fromisoformat)
    parser.add_argument(
        "--gateway", action="store_true", help="Read a bounded Redis sample as well"
    )
    args = parser.parse_args()
    with SessionLocal() as session:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        session.execute(text("SET LOCAL statement_timeout='5s'"))
        report = audit(session, args.start, args.end)
    if args.gateway:
        from app.core.redis_client import get_redis_client
        from app.services.llm.trial import PREFIX

        report["gateway"] = gateway_counts(get_redis_client(), PREFIX, args.start, args.end)
    print(json.dumps(report, sort_keys=True))
