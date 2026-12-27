"""Fence same-date A-share refreshes across scheduler and indicator workers.

Both history modes update the same latest cross-section. An expired owner,
unrelated market or partial run must never release a newer reservation.
"""

from datetime import date
from uuid import uuid4

from redis import Redis, WatchError

RESERVATION_SECONDS = 6 * 3600


def _keys(day: date) -> tuple[str, str]:
    base = f"ad_research:indicator:a_share:{day.isoformat()}:fh="
    return base + "False", base + "True"


def reserve(client: Redis, day: date, full: bool, marker: str) -> str | None:
    """Invalidate the old marker in the same transaction as the reservation."""
    keys = _keys(day)
    owner = uuid4().hex
    try:
        with client.pipeline() as pipe:
            pipe.watch(*keys)
            if pipe.exists(*keys):
                return None
            pipe.multi()
            pipe.set(keys[int(full)], owner, ex=RESERVATION_SECONDS)
            pipe.delete(marker)
            pipe.execute()
    except WatchError:
        return None
    return owner


def owns(client: Redis, day: date, full: bool, owner: str) -> bool:
    return client.get(_keys(day)[int(full)]) == owner


def snapshot(client: Redis, day: date, marker: str) -> tuple[str | None, bool]:
    """Also protect legacy reservations created just before a deployment."""
    value, recent, history = client.mget([marker, *_keys(day)])
    return value, recent is not None or history is not None


def finish(
    client: Redis,
    day: date,
    full: bool,
    owner: str | None,
    marker: str,
    payload: str,
    ttl: int,
) -> bool:
    """Publish and release atomically. Manual jobs cannot replace a reserved run."""
    keys = _keys(day)
    try:
        with client.pipeline() as pipe:
            pipe.watch(*keys)
            active = pipe.mget(keys)
            if active[int(full)] != owner or active[int(not full)] is not None:
                return False
            pipe.multi()
            pipe.set(marker, payload, ex=ttl)
            if owner:
                pipe.delete(keys[int(full)])
            pipe.execute()
    except WatchError:
        return False
    return True
