"""Operator-only standard Ark trial for one public news item. No subscription fallback."""

import hashlib
import json
import os
import time
from datetime import datetime
from email.utils import parsedate_to_datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.redis_client import get_redis_client
from app.services.news.sentiment import prompts

MODEL = "glm-5-3-flash-260828"
ENDPOINT = "https://ark.cn-beijing.volces.com/api/v3/chat/completions"
PREFIX = "llm:ark:pilot:v1:"
# Integer tenths of a micro-yuan. Published regular prices in CNY/M: 0.80 / 2.80.
CENT = 100_000
RESERVE = 2 * CENT
MAX_OUTPUT = 900
CATEGORIES = frozenset(
    "earnings m&a product macro regulation guidance analyst legal rumor geopolitics "
    "central_bank election trade_war sanction other".split()
)


class PilotBlocked(RuntimeError):
    """Safe for operator output. Never propagate provider messages or article text."""


class Symbol(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    symbol: str = Field(min_length=1, max_length=35)
    market: str = Field(min_length=1, max_length=16)
    confidence: float = Field(ge=0, le=1)


class Rating(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    symbols: list[Symbol] = Field(max_length=32)
    importance: int = Field(ge=1, le=5)
    event_category: str
    reasoning: str = Field(min_length=1, max_length=600)

    @field_validator("event_category")
    @classmethod
    def category(cls, value: str) -> str:
        if value not in CATEGORIES:
            raise ValueError("unknown event")
        return value


def prepare(title: str, body: str) -> dict:
    if not title.strip() or not body.strip():
        raise PilotBlocked("missing_source")
    messages = [
        {"role": "system", "content": prompts.ENTITY_EXTRACTION_SYSTEM},
        {
            "role": "user",
            "content": prompts.ENTITY_EXTRACTION_PROMPT.format(title=title, body=body),
        },
    ]
    if sum(len(m["content"].encode()) for m in messages) > 12_000:
        raise PilotBlocked("oversize")
    return {
        "model": MODEL,
        "messages": messages,
        "thinking": {"type": "disabled"},
        "max_tokens": MAX_OUTPUT,
        "response_format": {"type": "json_object"},
    }


# A conservative reservation survives timeouts and process death. No article or key in Redis.
_RESERVE = """
if redis.call('exists', KEYS[1]) == 1 then return 'cooldown' end
if redis.call('exists', KEYS[2]) == 1 then return 'duplicate' end
for i=3,4 do
  if tonumber(redis.call('hget',KEYS[i],'units') or '0') + tonumber(ARGV[1]) > tonumber(ARGV[i-1])
  then return 'budget' end
end
redis.call('set',KEYS[1],ARGV[4],'EX',180)
redis.call('set',KEYS[2],1,'EX',86400)
for i=3,4 do
  redis.call('hincrby',KEYS[i],'units',ARGV[1])
  redis.call('hincrby',KEYS[i],'attempts',1)
  redis.call('expire',KEYS[i],3456000)
end
return 'ok'
"""


# Never shorten a newer request's cooldown if a slow call outlived its reservation.
_SETTLE = """
for i=2,3 do
  redis.call('hincrby',KEYS[i],'units',ARGV[2])
  redis.call('hincrby',KEYS[i],ARGV[3],1)
  redis.call('hincrby',KEYS[i],'input_tokens',ARGV[5])
  redis.call('hincrby',KEYS[i],'output_tokens',ARGV[6])
end
if redis.call('get',KEYS[1]) == ARGV[1] or redis.call('ttl',KEYS[1]) < tonumber(ARGV[4])
then redis.call('set',KEYS[1],'cooldown','EX',ARGV[4]) end
return 1
"""


def ledger_keys() -> list[str]:
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    return [PREFIX + now.strftime(fmt) for fmt in ("%Y%m%d", "%Y%m")]


def _usage(data: dict) -> tuple[int, int]:
    usage = data["usage"]
    incoming, outgoing = usage["prompt_tokens"], usage["completion_tokens"]
    if any(type(x) is not int or x < 1 for x in (incoming, outgoing)):
        raise ValueError("missing usage")
    if usage.get("total_tokens", incoming + outgoing) != incoming + outgoing:
        raise ValueError("inconsistent usage")
    return incoming, outgoing


def _rating(data: dict) -> Rating:
    choice = data["choices"][0]
    if choice.get("finish_reason") != "stop":
        raise ValueError("unexpected response")
    return Rating.model_validate_json(choice["message"]["content"])


def run_once(title: str, body: str) -> Rating:
    payload = prepare(title, body)
    key = os.getenv("ALLOY_ARK_STANDARD_API_KEY", "").strip()
    try:
        cents = int(os.getenv("ARK_PILOT_MONTH_CENTS", "0"))
    except ValueError:
        raise PilotBlocked("invalid_budget") from None
    if not key or not 2 <= cents <= 100 or os.getenv("ARK_PILOT_ENABLED") != "1":
        raise PilotBlocked("disabled")
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    pause = PREFIX + "pause"
    ledger = ledger_keys()
    lease = uuid4().hex
    incoming = outgoing = 0
    try:
        r = get_redis_client()
        gate = r.eval(
            _RESERVE,
            4,
            pause,
            PREFIX + fingerprint,
            *ledger,
            RESERVE,
            10 * CENT,
            cents * CENT,
            lease,
        )
    except Exception:
        raise PilotBlocked("ledger_unavailable") from None
    if gate != "ok":
        raise PilotBlocked(gate)
    outcome, hold, charge, result = "network_error", 600, RESERVE, None
    try:
        response = httpx.post(
            ENDPOINT,
            json=payload,
            headers={"Authorization": "Bearer " + key},
            timeout=55,
            follow_redirects=False,
            trust_env=False,
        )
        if response.status_code == 200:
            outcome = "invalid_output"
            data = response.json()
            if data.get("model") != MODEL:
                raise ValueError("unexpected model")
            incoming, outgoing = _usage(data)
            charge = incoming * 8 + outgoing * 28
            if charge > RESERVE:
                outcome, hold = "over_reserve", 86400
            else:
                result = _rating(data)
                outcome, hold = "validated", 60
        else:
            outcome = f"http_{response.status_code}"
            hold = 3600 if response.status_code in {401, 402, 403, 429} else 600
            retry = response.headers.get("Retry-After", "")
            if retry:
                delay = (
                    int(retry)
                    if retry.isdecimal()
                    else int(parsedate_to_datetime(retry).timestamp() - time.time()) + 1
                )
                hold = max(hold, delay)
    except (
        httpx.HTTPError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
        OverflowError,
    ):
        pass
    try:
        r.eval(
            _SETTLE, 3, pause, *ledger, lease, charge - RESERVE, outcome, hold, incoming, outgoing
        )
    except Exception:
        raise PilotBlocked("ledger_unavailable") from None
    if result is None:
        raise PilotBlocked(outcome)
    return result
