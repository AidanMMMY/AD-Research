"""MiniMax subscription workflows. Keep historic Redis keys for usage continuity.

All processes share the durable Redis database. Store numeric usage, times and
bounded classifications only. Do not put prompts, identities or keys in telemetry.
"""

import contextlib
import json
import logging
import os
import time
from collections import Counter
from contextvars import ContextVar
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from uuid import uuid4

import httpx

from app.core.redis_client import get_redis_client

log = logging.getLogger(__name__)
PREFIX = "llm:m3:trial:"
WEEK = 7 * 86400
WINDOW = 5 * 3600
_IN_DIGEST = ContextVar("digest_owner", default=False)
REVIEWS = {"report_evidence", "report_review", "report_edit"}
WORKFLOWS = {*REVIEWS, "reading_diagnosis", "digest", "rating", "news_summary", "news_translate", "report_summary"}
FORUM = {"forum_author", "forum_critic"}
OPTIONAL = {"translate", "summary", "article"} | FORUM
_KIND = ContextVar("m3_request_kind", default="")


class TrialPaused(RuntimeError):
    """Safe for application logs. Upstream exception bodies must not escape."""


class SlotDeferred(TrialPaused):
    """The local gate declined a slot before making any provider request."""

    def __init__(self, *, busy: bool):
        self.reason = "busy" if busy else "cooldown"
        super().__init__("M3 busy" if busy else "M3 cooling down")


class BatchRejected(TrialPaused):
    """A translation request returned 422. No attribution to a particular article."""


class OutputTruncated(TrialPaused):
    """A verified subscription response exhausted its completion allowance."""


class ReviewUpstreamDelay(TrialPaused):
    """A completed transient gateway error, never a timeout or unknown outcome."""

    def __init__(self, seconds: int):
        super().__init__("Review upstream unavailable")
        self.seconds = seconds


def enabled():
    return bool(os.getenv("M3_TRIAL_USER_ID", "").strip())


def uses_ark():
    return enabled() and os.getenv("ALLOY_PERSONAL_TEXT_BACKEND", "minimax") == "ark"


def workflows():
    """Require the configured subscription, never the Ark or pay-as-you-go route."""
    return (
        enabled()
        and not uses_ark()
        and os.getenv("M3_WORKFLOWS_ENABLED") == "1"
        and os.getenv("MINIMAX_CN_API_KEY", "").startswith("sk-cp-")
    )


@contextlib.contextmanager
def workflow(kind):
    """Trusted scheduler paths only. The owner is checked at each job start."""
    if kind == "report_edit" and not (_IN_DIGEST.get() and request_kind() == "digest"):
        raise TrialPaused("Editing requires an active digest workflow")
    if not workflows() or kind not in WORKFLOWS:
        raise TrialPaused("Scheduled subscription unavailable")
    from app.core.database import SessionLocal
    from app.models.user import User

    uid = os.environ["M3_TRIAL_USER_ID"].strip()
    if not uid.isdecimal() or int(uid) <= 0:
        raise TrialPaused("Invalid subscription owner")
    with SessionLocal() as db:
        if not db.query(User.id).filter(User.id == int(uid), User.is_active.is_(True)).first():
            raise TrialPaused("Inactive subscription owner")
    parent = _IN_DIGEST.set(kind == "digest" or _IN_DIGEST.get())
    token = _KIND.set(kind)
    try:
        yield
    finally:
        _KIND.reset(token)
        _IN_DIGEST.reset(parent)


def spaced_news():
    """Opt in only on the existing subscription and multilingual scheduler."""
    return (
        workflows()
        and os.getenv("NEWS_MULTILINGUAL_TRANSLATION") == "1"
        and os.getenv("NEWS_SPACED_DRAINS") == "1"
    )


def deferral_reason():
    if not workflows():
        return "personal_trial"  # Existing ETL reason, kept for historical dashboards.
    if state():
        return "subscription_cooldown"
    return "generation_busy"


def deferred():
    """Leave the next generation slot to the digest during its scheduled run."""
    if not workflows() or state():
        return True
    r = get_redis_client()
    return bool(r.exists("lock:daily_digest", PREFIX + "inflight"))


@contextlib.contextmanager
def scheduled(kind):
    """Only the registered, fresh-data drains may use the subscription."""
    from app.core.redis_client import redis_lock

    if not enabled():
        yield True
        return
    if deferred():
        yield False
        return
    with redis_lock("m3_scheduled_news", expire_seconds=600) as acquired:
        if not acquired or deferred() or _translation_paused(get_redis_client(), kind):
            yield False
            return
        with workflow(kind):
            yield True


def fresh_news(article):
    # News timestamps are naive UTC. Never drain old backlogs on enablement.
    from datetime import timedelta

    now = datetime.now(UTC).replace(tzinfo=None)
    return (
        article.published_at.between(now - timedelta(hours=1), now),
        article.duplicate_of.is_(None),
    )


def request_kind():
    return _KIND.get()


def owner(user):
    expected = os.getenv("M3_TRIAL_USER_ID", "").strip()
    return expected.isdecimal() and int(expected) > 0 and str(getattr(user, "id", None)) == expected


@contextlib.contextmanager
def scope(user, kind):
    allowed = owner(user) and kind in OPTIONAL | {"chat", "research"}
    if kind in FORUM:
        allowed = allowed and workflows()
    token = _KIND.set(kind if allowed else "")
    try:
        yield
    finally:
        _KIND.reset(token)


def permitted():
    return not enabled() or bool(_KIND.get())


def _append(r, name, event, count):
    with r.pipeline() as pipe:
        key = PREFIX + name
        pipe.lpush(key, json.dumps(event))
        pipe.ltrim(key, 0, count - 1)
        pipe.expire(key, WEEK * 2)
        pipe.execute()


def record_output(kind, selected, saved, cached=0):
    if workflows() and kind in WORKFLOWS:
        with contextlib.suppress(Exception):
            _append(
                get_redis_client(),
                "outputs",
                {
                    "kind": kind,
                    "at": int(time.time()),
                    "selected": int(selected),
                    "saved": int(saved),
                    "cached": int(cached),
                },
                12000,
            )


# Separate scheduler outcomes from provider attempts and confirmed article writes.
# At one dispatch per minute a bounded list covers just over a day.
_RATING_HISTORY = 1500
_RATING_OUTCOMES = frozenset({
    "generation_busy", "subscription_cooldown", "rating_lock",
    "no_claim", "written", "unwritten", "error",
})


def record_rating_tick(outcome: str) -> None:
    if not workflows() or outcome not in _RATING_OUTCOMES:
        return
    with contextlib.suppress(Exception):
        _append(
            get_redis_client(), "rating_ticks",
            {"at": int(time.time()), "outcome": outcome}, _RATING_HISTORY,
        )


def _rating_counts(r, now: float) -> dict:
    counts = {label: Counter() for label in ("1h", "5h", "24h")}
    try:
        events = r.lrange(PREFIX + "rating_ticks", 0, _RATING_HISTORY - 1)
    except Exception:
        return {}
    for raw in events:
        try:
            tick = json.loads(raw)
            at, outcome = tick["at"], tick["outcome"]
        except (ValueError, TypeError, KeyError):
            continue
        if type(at) is not int or not isinstance(outcome, str) or outcome not in _RATING_OUTCOMES:
            continue
        for label, seconds in (("1h", 3600), ("5h", WINDOW), ("24h", 86400)):
            if now - seconds < at <= now:
                counts[label][outcome] += 1
    return {label: dict(values) for label, values in counts.items()}


def _percentage(value):
    number = float(str(value).removesuffix("%"))
    if not 0 <= number <= 100:
        raise ValueError("bad percentage")
    return number


def _fetch():
    key = os.environ["MINIMAX_CN_API_KEY"]
    response = httpx.get(
        "https://api.minimax.cn/backend/account/token_plan/remains_percent",
        headers={"Authorization": "Bearer " + key},
        timeout=5,
        follow_redirects=False,
    )
    response.raise_for_status()
    body = response.json()
    if body["base_resp"]["status_code"] != 0:
        raise ValueError("quota unavailable")
    row = next(x for x in body["model_remains"] if x["model_name"] == "general")
    return {
        "at": int(time.time()),
        "five_pct": _percentage(row["current_interval_used_percent"]),
        "week_pct": _percentage(row["current_weekly_used_percent"]),
        "five_end": int(row["end_time"]) // 1000,
        "week_end": int(row["weekly_end_time"]) // 1000,
    }


def quota(r):
    cached = r.get(PREFIX + "quota")
    if cached:
        return json.loads(cached)
    # Single reader. Failed checks cannot cause a generation or a probe storm.
    if not r.set(PREFIX + "read", 1, nx=True, ex=30):
        raise TrialPaused("M3 usage check pending")
    try:
        data = _fetch()
    except Exception:
        r.set(PREFIX + "read", 1, ex=300)
        raise TrialPaused("M3 usage check failed") from None
    r.set(PREFIX + "quota", json.dumps(data), ex=60)
    _append(r, "samples", data, 1200)
    return data


def observe():
    if not enabled() or uses_ark():
        return
    try:
        q = quota(get_redis_client())
        if max(q["five_pct"], q["week_pct"]) >= 60:
            log.warning("M3 usage 5h=%s%% week=%s%%", q["five_pct"], q["week_pct"])
    except Exception:
        log.warning("M3 usage observation unavailable")


# Preserve structured provider hints only. Never parse free text, include
# field values, retain nested paths or infer a cause from the status alone.
_REQUEST_FIELDS = (
    "model",
    "messages",
    "temperature",
    "max_tokens",
    "max_completion_tokens",
    "reasoning_effort",
    "thinking",
    "response_format",
    "stream",
    "tools",
)
_REQUEST_CODES = ("context_length_exceeded", "content_policy_violation")
_HINTS = (*_REQUEST_FIELDS, *_REQUEST_CODES, "multiple", "unspecified")


def _validation_hint(exc) -> str:
    body = getattr(exc, "body", None)
    if not isinstance(body, dict):
        return "unspecified"
    error = body.get("error", body)
    if isinstance(error, dict):
        if error.get("code") in _REQUEST_CODES:
            return error["code"]
        if error.get("param") in _REQUEST_FIELDS:
            return error["param"]
    fields = set()
    detail = body.get("detail")
    if isinstance(detail, list):
        for item in detail[:16]:
            loc = item.get("loc") if isinstance(item, dict) else None
            if (
                isinstance(loc, list)
                and len(loc) >= 2
                and loc[0] == "body"
                and loc[1] in _REQUEST_FIELDS
            ):
                fields.add(loc[1])
    if len(fields) > 1:
        return "multiple"
    return next(iter(fields), "unspecified")


def classify(exc):
    status = getattr(exc, "status_code", None)
    body = getattr(exc, "body", None)
    error = body.get("error", body) if isinstance(body, dict) else {}
    raw = error.get("code") if isinstance(error, dict) else None
    code = str(raw or getattr(exc, "code", ""))
    code = code if code.isdecimal() and len(code) <= 6 else ""
    msg = str(exc).lower()
    if code in ("2056", "2067"):
        reason = "plan"
    elif status in (401, 402, 403) or code in ("1004", "1008", "2061", "2068"):
        reason = "account"
    elif code == "2046" or (status == 429 and "tpm" in msg):
        reason = "tpm"
    elif code in ("1002", "2045") or (status == 429 and "rpm" in msg):
        reason = "rpm"
    elif status == 429 or code == "2062":
        reason = "throttle"
    elif isinstance(exc, TrialPaused):
        reason = "invalid_output"
    else:
        reason = "upstream"
    headers = getattr(getattr(exc, "response", None), "headers", {})
    after = headers.get("retry-after", "")
    try:
        seconds = int(float(after)) + 1
    except (TypeError, ValueError, OverflowError):
        seconds = 0
        with contextlib.suppress(ValueError, TypeError, OverflowError):
            seconds = int(parsedate_to_datetime(after).timestamp() - time.time()) + 1
    return reason, status, code, max(0, seconds)


def _translation_paused(r, kind):
    return kind == "news_translate" and r.exists(PREFIX + "translation:pause")


def _delay(r, reason, q, after, *, translation_only=False):
    prefix = PREFIX + "translation:" if translation_only else PREFIX
    failures = r.incr(prefix + "failures")
    r.expire(prefix + "failures", WEEK)
    cooldown = min(1800, 90 * 2 ** min(failures - 1, 5))
    if reason == "plan":
        reset = q.get("week_end") if q.get("week_pct", 0) >= 100 else q.get("five_end")
        remaining = int(reset or 0) - int(time.time())
        cooldown = remaining if remaining > 0 else 1800
    if reason == "account":
        cooldown = 86400
    seconds = max(after, cooldown)
    r.set(prefix + "pause", reason, ex=seconds)
    r.set(prefix + "recover", 1, ex=seconds + 600)
    return seconds


def _record_attempt(r):
    now = time.time()
    key = PREFIX + "attempts"
    with r.pipeline() as pipe:
        pipe.zremrangebyscore(key, "-inf", now - WEEK)
        pipe.zadd(key, {uuid4().hex: now})
        pipe.expire(key, WEEK)
        pipe.execute()


def _blocked(reason):
    """Count local gate refusals only. Telemetry failures must never allow a request."""
    with contextlib.suppress(Exception):
        _append(get_redis_client(), "blocked", {"at": int(time.time()), "reason": reason}, 1000)


def preflight_blocked():
    """Only for explicit actions. Health checks must continue to use state()."""
    current = state()
    if current and permitted() and not uses_ark():
        code = current.get("state")
        _blocked("preflight_" + (code if code in {"cooldown", "quota"} else "unknown"))
    return bool(current)


@contextlib.contextmanager
def reservation():
    if not enabled():
        yield {}
        return
    if not permitted():
        raise TrialPaused("M3 restricted")
    kind = _KIND.get()
    event = None
    try:
        r = get_redis_client()
        if r.exists(PREFIX + "pause") or _translation_paused(r, kind):
            raise SlotDeferred(busy=False)
        # A scheduled digest may wait for the current operation to finish.
        lock = r.lock(
            PREFIX + "inflight", timeout=150, blocking_timeout=75 if kind in REVIEWS or kind == "digest" else 3
        )
        if not lock.acquire(blocking=kind not in OPTIONAL):
            raise SlotDeferred(busy=True)
        try:
            if r.exists(PREFIX + "pause") or _translation_paused(r, kind):
                raise SlotDeferred(busy=False)
            if (kind in (WORKFLOWS | FORUM) - {"digest"} and not (kind in REVIEWS and _IN_DIGEST.get())
                    and r.exists("lock:daily_digest")):
                raise SlotDeferred(busy=True)
            _record_attempt(r)
            event = {"at": int(time.time()), "kind": kind}
            try:
                yield event
            except Exception as exc:
                reason, status, code, after = classify(exc)
                q = {}
                if reason == "plan":
                    with contextlib.suppress(Exception):
                        q = quota(r)
                # A rejected translation payload must not cancel the next scheduled digest.
                # Account/quota failures and explicit Retry-After stay global.
                local = (kind == "news_translate" and status == 422
                         and reason == "upstream" and not after)
                # Output exhaustion belongs to this response, never to the subscription.
                truncated = event.get("finish") == "length" and reason == "invalid_output" and not after
                seconds = 0 if truncated else _delay(r, reason, q, after, translation_only=local)
                if truncated:
                    event["cooldown_scope"] = "response"
                if local:
                    event["cooldown_scope"] = kind
                if status == 422:
                    event["validation"] = _validation_hint(exc)
                event.update(
                    result=reason, http=status or event.get("http"), code=code, cooldown=seconds
                )
                log.warning(
                    "M3 request failed reason=%s http=%s code=%s seconds=%s", reason, status, code, seconds
                )
                if kind == "news_translate" and status == 422 and reason == "upstream":
                    raise BatchRejected("Translation batch rejected") from None
                if isinstance(exc, OutputTruncated):
                    raise OutputTruncated("Subscription output truncated") from None
                if (
                    _IN_DIGEST.get() and kind in {"report_evidence", "report_review"}
                    and reason == "upstream" and status in (502, 503, 529)
                ):
                    raise ReviewUpstreamDelay(seconds) from None
                raise TrialPaused("M3 temporarily unavailable") from None
            else:
                event.update(result="ok", http=200)
                r.delete(PREFIX + "failures")
                if kind == "news_translate":
                    r.delete(PREFIX + "translation:failures")
            finally:
                event["finished"] = int(time.time())
                _append(r, "events", event, 15000)
        finally:
            lock.release()
    except TrialPaused as exc:
        if event is None:
            _blocked(exc.reason if isinstance(exc, SlotDeferred) else "usage_check")
        raise
    except Exception:
        if event is None:
            _blocked("control")
        raise TrialPaused("M3 control unavailable") from None


def pause_seconds(redis, key: str) -> int | None:
    """Match the reservation's EXISTS check even when Redis TTL rounds to zero."""
    ms = redis.pttl(key)
    if ms == -2:
        return 0
    if ms < 0:
        return None  # Existing key without an expiry. Do not advertise readiness.
    return max(1, (ms + 999) // 1000)


def state():
    """Read-only UI status. No quota request or generation on a health probe."""
    if uses_ark():
        from app.services.llm.ark_standard import state as ark_state

        return ark_state()
    try:
        r = get_redis_client()
        ttl = pause_seconds(r, PREFIX + "pause")
        if ttl is None:
            return {"available": False, "state": "unknown"}
        if ttl > 0:
            reason = r.get(PREFIX + "pause")
            status = {"plan": "quota", "account": "auth"}.get(reason, "cooldown")
            return {"available": False, "state": status, "retry_after": ttl}
        return {}
    except Exception:
        return {"available": False, "state": "unknown"}


def _by_workflow(rows, writes):
    """Attribute calls and confirmed business writes independently of billing."""
    groups = {}
    for event in rows:
        groups.setdefault(event["kind"], []).append(event)
    saved = {}
    for write in writes:
        saved.setdefault(write["kind"], []).append(write)
    result = {}
    for kind in sorted(groups.keys() | saved.keys()):
        events = groups.get(kind, [])
        outcomes = saved.get(kind, [])
        tokens = {}
        for field in ("input", "output", "cached_input", "reasoning_output"):
            values = [e[field] for e in events if field in e]
            tokens[field] = {
                "total": sum(values) if values else None,
                "reported_calls": len(values),
            }
        validation = Counter(
            e["validation"] if e.get("validation") in _HINTS else "unrecorded"
            for e in events
            if e.get("http") == 422
        )
        invalid = Counter(
            (
                e["finish"]
                if e.get("finish") in ("stop", "length", "content_filter", "other")
                else "unknown"
            )
            for e in events
            if e.get("http") == 200 and e.get("result") == "invalid_output"
        )
        result[kind] = {
            "calls": len(events),
            "requested_models": dict(Counter(e["requested"] for e in events if e.get("requested"))),
            "returned_models": dict(Counter(e["model"] for e in events if e.get("model"))),
            "ok": sum(e["result"] == "ok" for e in events),
            "http_429": sum(e.get("http") == 429 for e in events),
            "http_422": validation.total(),
            "validation_422": dict(validation),
            "invalid_http_200": invalid.total(),
            "invalid_finish": dict(invalid),
            "tokens": tokens,
            "writes": (
                {k: sum(w[k] for w in outcomes) for k in ("selected", "saved", "cached")}
                if outcomes
                else None
            ),
        }
    return result


def report():
    """No credentials, prompts, IDs, content or upstream messages in output."""
    r = get_redis_client()
    now = time.time()
    blocked = [json.loads(s) for s in r.lrange(PREFIX + "blocked", 0, -1)]
    events = [json.loads(s) for s in r.lrange(PREFIX + "events", 0, -1)]
    writes = [json.loads(s) for s in r.lrange(PREFIX + "outputs", 0, -1)]
    samples = [json.loads(s) for s in r.lrange(PREFIX + "samples", 0, -1)]
    result = {
        "utc": datetime.now(UTC).isoformat(),
        "enabled": enabled(),
        "pause_seconds": pause_seconds(r, PREFIX + "pause"),
        "latest": samples[:1],
        "recent": events[:8],
        "writes": writes[:12],
        "rating_ticks": _rating_counts(r, now),
    }
    for label, period in (("5h", WINDOW), ("24h", 86400), ("7d", WEEK)):
        rows = [e for e in events if e["at"] > now - period]
        checks = [s for s in samples if s["at"] > now - period]
        result[label] = {
            "attempts": r.zcount(PREFIX + "attempts", now - period, "+inf"),
            "events_capped": len(events) >= 15000 and events[-1]["at"] > now - period,
            "writes_capped": len(writes) >= 12000 and writes[-1]["at"] > now - period,
            "by_workflow": _by_workflow(rows, [w for w in writes if w["at"] > now - period]),
            "results": dict(Counter(e["result"] for e in rows)),
            "provider_http": dict(Counter(str(e["http"]) for e in rows if e.get("http"))),
            "local_blocks": dict(Counter(e["reason"] for e in blocked if e["at"] > now - period)),
            "block_history_capped": len(blocked) >= 1000 and blocked[-1]["at"] > now - period,
            "actions": dict(Counter(e["kind"] for e in rows)),
            "tokens": {k: sum(e.get(k, 0) for e in rows) for k in ("input", "output")},
            "samples": len(checks),
            "peaks": {
                k: max((s[k] for s in checks), default=None) for k in ("five_pct", "week_pct")
            },
        }
    return result


if __name__ == "__main__":
    print(json.dumps(report()))
