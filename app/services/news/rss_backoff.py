"""Shared HTTP cooldown for hourly RSS batches and discovery."""

from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

from redis.exceptions import ResponseError


def cooldown(response):
    default = 86400 if response.status_code in (401, 403, 404, 410, 451) else 3600
    raw = response.headers.get("retry-after", "")
    if raw.isascii() and raw.isdigit() and len(raw) <= 12:
        return max(default, int(raw))
    try:
        return max(
            default, int((parsedate_to_datetime(raw) - datetime.now(UTC)).total_seconds()) + 1
        )
    except (ValueError, TypeError, OverflowError):
        return default


# Discovery and hourly jobs can receive responses for the same host out of order.
# Extend the shared gate atomically. Count refusals, never local cooldown skips.
_DEFER = """
local seconds = tonumber(ARGV[1])
if ARGV[2] == '429' then
    local strikes = redis.call('INCR', KEYS[2])
    redis.call('EXPIRE', KEYS[2], 43200)
    local delays = {3600, 7200, 14400, 21600}
    seconds = math.max(seconds, delays[math.min(strikes, #delays)])
end
local remaining = redis.call('PTTL', KEYS[1])
if remaining ~= -1 and remaining < seconds * 1000 then
    redis.call('SET', KEYS[1], '1', 'EX', seconds)
end
"""


def defer(state, key: str, response) -> None:
    """Respect longer Retry-After values. Forget host pressure after 12 quiet hours."""
    seconds = cooldown(response)
    if not hasattr(state, "eval"):
        # Simple in-memory stores support only the original fixed cooldown.
        state.set(key, "1", ex=seconds)
        return
    try:
        state.eval(_DEFER, 2, key, key + ":429", seconds, response.status_code)
    except ResponseError:
        # Preserve the upstream wait even when scripting is unavailable (Redis 7).
        with state.pipeline() as pipe:
            pipe.set(key, "1", nx=True, ex=seconds)
            pipe.expire(key, seconds, gt=True)
            pipe.execute()
