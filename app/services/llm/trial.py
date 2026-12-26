"""Personal M3 trial. Only explicit, authenticated actions can reserve generation.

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
# Conservative local attempt ceilings, independent of shared account percentages.
LIMITS = ((60, 4), (WINDOW, 12), (WEEK, 48))
OPTIONAL = {"translate", "summary", "article"}
_KIND = ContextVar("m3_request_kind", default="")


class TrialPaused(RuntimeError):
    """Safe for application logs. Upstream exception bodies must not escape."""


def enabled():
    return bool(os.getenv("M3_TRIAL_USER_ID", "").strip())


def uses_ark():
    return enabled() and os.getenv("ALLOY_PERSONAL_TEXT_BACKEND", "minimax") == "ark"


def request_kind():
    return _KIND.get()


def owner(user):
    expected = os.getenv("M3_TRIAL_USER_ID", "").strip()
    return expected.isdecimal() and int(expected) > 0 and str(getattr(user, "id", None)) == expected


@contextlib.contextmanager
def scope(user, kind):
    allowed = owner(user) and kind in OPTIONAL | {"chat", "research"}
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


def _delay(r, reason, q, after):
    failures = r.incr(PREFIX + "failures")
    r.expire(PREFIX + "failures", WEEK)
    cooldown = min(1800, 90 * 2 ** min(failures - 1, 5))
    if reason == "plan":
        reset = q["week_end"] if q["week_pct"] >= 90 else q["five_end"]
        cooldown = max(1800, reset - int(time.time()))
    if reason == "account":
        cooldown = 86400
    seconds = max(after, cooldown)
    r.set(PREFIX + "pause", reason, ex=seconds)
    r.set(PREFIX + "recover", 1, ex=seconds + 600)
    return seconds


def _budget(r, kind, q):
    now = time.time()
    low = kind in OPTIONAL
    if r.exists(PREFIX + "pause"):
        raise TrialPaused("M3 cooling down")
    if low and r.exists(PREFIX + "recover"):
        raise TrialPaused("M3 recovery")
    if max(q["five_pct"], q["week_pct"]) >= (60 if low else 85):
        raise TrialPaused("M3 reserve protected")
    key = PREFIX + "attempts"
    r.zremrangebyscore(key, "-inf", now - WEEK)
    for period, limit in LIMITS:
        if r.zcount(key, now - period, "+inf") >= limit:
            raise TrialPaused("M3 local budget")
    if low and r.zcount(PREFIX + "optional", now - WINDOW, "+inf") >= 3:
        raise TrialPaused("M3 interactive reserve")
    ticket = uuid4().hex
    with r.pipeline() as pipe:
        pipe.zadd(key, {ticket: now})
        pipe.expire(key, WEEK)
        if low:
            pipe.zadd(PREFIX + "optional", {ticket: now})
            pipe.expire(PREFIX + "optional", WINDOW)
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
        # One generation slot. Only interactive tasks may wait briefly for it.
        lock = r.lock(PREFIX + "inflight", timeout=150, blocking_timeout=3)
        if not lock.acquire(blocking=kind not in OPTIONAL):
            raise TrialPaused("M3 busy")
        try:
            q = quota(r)
            _budget(r, kind, q)
            event = {"at": int(time.time()), "kind": kind}
            try:
                yield event
            except Exception as exc:
                reason, status, code, after = classify(exc)
                seconds = _delay(r, reason, q, after)
                event.update(
                    result=reason, http=status or event.get("http"), code=code, cooldown=seconds
                )
                log.warning(
                    "M3 paused reason=%s http=%s code=%s seconds=%s", reason, status, code, seconds
                )
                raise TrialPaused("M3 temporarily unavailable") from None
            else:
                event.update(result="ok", http=200)
                r.delete(PREFIX + "failures")
            finally:
                event["finished"] = int(time.time())
                _append(r, "events", event, 500)
        finally:
            lock.release()
    except TrialPaused as exc:
        if event is None:
            _blocked(
                {
                    "M3 busy": "busy",
                    "M3 cooling down": "cooldown",
                    "M3 recovery": "recovery",
                    "M3 reserve protected": "watermark",
                    "M3 local budget": "local_budget",
                    "M3 interactive reserve": "interactive_reserve",
                }.get(str(exc), "usage_check")
            )
        raise
    except Exception:
        if event is None:
            _blocked("control")
        raise TrialPaused("M3 control unavailable") from None


def state():
    """Read-only UI status. No quota request or generation on a health probe."""
    if uses_ark():
        from app.services.llm.ark_standard import state as ark_state

        return ark_state()
    try:
        r = get_redis_client()
        ttl = r.ttl(PREFIX + "pause")
        if ttl > 0:
            return {"available": False, "state": "cooldown", "retry_after": ttl}
        data = json.loads(r.get(PREFIX + "quota") or "{}")
        if max(data.get("five_pct", 0), data.get("week_pct", 0)) >= 85:
            return {"available": False, "state": "quota", "retry_after": 60}
        now = time.time()
        for period, limit in reversed(LIMITS):
            start = r.zrangebyscore(PREFIX + "attempts", now - period, "+inf", withscores=True)
            if len(start) >= limit:
                return {
                    "available": False,
                    "state": "cooldown",
                    "retry_after": max(1, int(start[0][1] + period - now) + 1),
                }
        return {}
    except Exception:
        return {"available": False, "state": "unknown"}


def report():
    """No credentials, prompts, IDs, content or upstream messages in output."""
    r = get_redis_client()
    now = time.time()
    blocked = [json.loads(s) for s in r.lrange(PREFIX + "blocked", 0, -1)]
    events = [json.loads(s) for s in r.lrange(PREFIX + "events", 0, -1)]
    samples = [json.loads(s) for s in r.lrange(PREFIX + "samples", 0, -1)]
    result = {
        "utc": datetime.now(UTC).isoformat(),
        "enabled": enabled(),
        "pause_seconds": max(0, r.ttl(PREFIX + "pause")),
        "latest": samples[:1],
        "recent": events[:8],
    }
    for label, period in (("5h", WINDOW), ("24h", 86400), ("7d", WEEK)):
        rows = [e for e in events if e["at"] > now - period]
        checks = [s for s in samples if s["at"] > now - period]
        result[label] = {
            "attempts": r.zcount(PREFIX + "attempts", now - period, "+inf"),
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
