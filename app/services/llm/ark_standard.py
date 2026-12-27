"""Opt-in standard Ark text API for owner-initiated actions only.

The personal Agent Plan and the operator's news pilot are never used here.
An unconfirmed request retains the full reservation. No SDK retries or failover.
"""

import json
import math
import os
import time
from datetime import datetime
from email.utils import parsedate_to_datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx

from app.core.redis_client import get_redis_client
from app.services.llm import trial
from app.services.llm.ark_pilot import _RESERVE, _SETTLE, CENT, ENDPOINT, _usage
from app.services.llm.base import LLMProvider, strip_think_tags

MODEL = "deepseek-v4-1-flash-economy-261214"
PREFIX = "llm:ark:owner:v1:"
RESERVATION = 10 * CENT
# Conservative peak CNY/M, without discounts. Re-verify before enabling.
INPUT_UNITS, OUTPUT_UNITS = 16, 64


def budget():
    try:
        cents = int(os.getenv("ALLOY_ARK_MONTH_CENTS", "0"))
    except ValueError:
        return 0
    if (
        not trial.uses_ark()
        or os.getenv("ALLOY_ARK_ALLOW_BILLING") != "1"
        or not os.getenv("ALLOY_ARK_STANDARD_API_KEY", "").strip()
        or os.getenv("ARK_PILOT_ENABLED") == "1"
        or not 10 <= cents <= 3000
    ):
        return 0
    return cents * CENT


def ledger():
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    return [PREFIX + now.strftime(fmt) for fmt in ("%Y%m%d", "%Y%m")]


def state():
    """Read local counters only. No provider call, even if credentials are present."""
    limit = budget()
    if not limit:
        return {"available": False, "state": "unconfigured"}
    try:
        r = get_redis_client()
        ttl = trial.pause_seconds(r, PREFIX + "pause")
        if ttl is None:
            return {"available": False, "state": "unknown"}
        if ttl > 0:
            return {"available": False, "state": "cooldown", "retry_after": ttl}
        for key, cap in zip(ledger(), (min(limit, 100 * CENT), limit), strict=True):
            if int(r.hget(key, "units") or 0) + RESERVATION > cap:
                return {"available": False, "state": "quota"}
        return {}
    except Exception:
        return {"available": False, "state": "unknown"}


def _hold(response):
    seconds = 3600 if response.status_code in (401, 402, 403, 429) else 600
    retry = response.headers.get("Retry-After")
    if retry:
        try:
            delay = (
                int(retry)
                if retry.isdecimal()
                else math.ceil(parsedate_to_datetime(retry).timestamp() - time.time())
            )
            seconds = max(seconds, delay)
        except (ValueError, OverflowError, TypeError):
            pass
    return seconds


class ArkStandardProvider(LLMProvider):
    model = MODEL

    @property
    def is_available(self):
        return bool(budget() and trial.permitted())

    def check_health(self):
        return self.is_available and not state()

    def complete(self, prompt, system=None, max_tokens=1024, temperature=0.7):
        return self.chat([{"role": "user", "content": prompt}], system, max_tokens, temperature)

    def chat(self, messages, system=None, max_tokens=1024, temperature=0.7):
        limit = budget()
        kind = trial.request_kind()
        if not limit or not kind:
            raise trial.TrialPaused("Ark restricted")
        rows = ([{"role": "system", "content": system}] if system else []) + list(messages)
        if (
            not 0 < max_tokens <= 4096
            or not 0 < len(rows) <= 64
            or any(
                not isinstance(m.get("content"), str)
                or m.get("role") not in {"system", "assistant", "user"}
                for m in rows
            )
        ):
            raise trial.TrialPaused("Unsupported Ark request")
        payload = {
            "model": MODEL,
            "messages": [{"role": m["role"], "content": m["content"]} for m in rows],
            "thinking": {"type": "disabled"},
            "max_tokens": max_tokens,
            "stream": False,
        }
        if len(json.dumps(payload, ensure_ascii=False).encode()) > 24000:
            raise trial.TrialPaused("Ark input limit")
        daily, monthly = min(limit, 100 * CENT), limit
        if kind in trial.OPTIONAL:
            daily, monthly = daily * 4 // 5, monthly * 4 // 5
        keys, lease = ledger(), uuid4().hex
        pause = PREFIX + "pause"
        # A fresh request ID avoids sharing private prompts or answers in Redis.
        try:
            r = get_redis_client()
            gate = r.eval(
                _RESERVE,
                4,
                pause,
                PREFIX + "request:" + lease,
                *keys,
                RESERVATION,
                daily,
                monthly,
                lease,
            )
        except Exception:
            raise trial.TrialPaused("Ark ledger unavailable") from None
        if gate != "ok":
            raise trial.TrialPaused("Ark local limit")
        incoming = outgoing = 0
        outcome, hold, charge, answer = "network_error", 600, RESERVATION, None
        try:
            response = httpx.post(
                ENDPOINT,
                json=payload,
                timeout=60,
                follow_redirects=False,
                trust_env=False,
                headers={
                    "Authorization": "Bearer " + os.environ["ALLOY_ARK_STANDARD_API_KEY"].strip()
                },
            )
            if response.status_code != 200:
                outcome, hold = "http_" + str(response.status_code), _hold(response)
            else:
                outcome = "invalid_output"
                body = response.json()
                if body.get("model") != MODEL:
                    raise ValueError("model mismatch")
                incoming, outgoing = _usage(body)
                charge = incoming * INPUT_UNITS + outgoing * OUTPUT_UNITS
                if charge > RESERVATION:
                    outcome, hold = "over_reserve", 86400
                else:
                    choice = body["choices"][0]
                    text = choice["message"]["content"]
                    if choice["finish_reason"] == "stop" and isinstance(text, str):
                        answer = strip_think_tags(text).strip()
                        if answer:
                            outcome, hold = "validated_" + kind, 15
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError):
            pass
        try:
            r.eval(
                _SETTLE,
                3,
                pause,
                *keys,
                lease,
                charge - RESERVATION,
                outcome,
                hold,
                incoming,
                outgoing,
            )
        except Exception:
            raise trial.TrialPaused("Ark ledger unavailable") from None
        if not answer:
            raise trial.TrialPaused("Ark " + outcome)
        return answer
