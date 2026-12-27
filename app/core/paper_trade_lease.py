"""Renew the scheduled paper-trade lock only while its owner makes progress."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from time import monotonic

from redis.exceptions import RedisError
from redis.lock import Lock

from app.core.redis_client import get_redis_client

logger = logging.getLogger(__name__)


class PaperLeaseLost(RuntimeError):
    """Stop the entire scheduled batch, even if there are more accounts."""


class PaperBudgetExpired(RuntimeError):
    """End a partial simulation without retrying it or claiming lock loss."""


class PaperTradeLease:
    def __init__(self, lock: Lock):
        self._lock = lock
        now = monotonic()
        self._next_check = now + 300
        self._deadline = now + 1200

    def check_budget(self) -> None:
        # Cooperative cutoff across all accounts. Never interrupt a DB commit.
        if monotonic() >= self._deadline:
            raise PaperBudgetExpired("Scheduled simulation reached its 20 minute budget")

    def checkpoint(self, *, before_fill: bool = False) -> None:
        # No independent timer that could keep a stalled operation alive.
        # Every actual fill also checks ownership after external quote I/O.
        self.check_budget()
        if not before_fill and monotonic() < self._next_check:
            return
        try:
            self._lock.reacquire()  # Redis compares the token and resets the TTL atomically.
        except RedisError as exc:
            raise PaperLeaseLost("Cannot confirm paper_trade_auto lock ownership") from exc
        self.check_budget()
        self._next_check = monotonic() + 300


@contextmanager
def paper_trade_lease() -> Iterator[PaperTradeLease | None]:
    # Same key and expiry as the old scheduler. Never renew or release a
    # replacement owner's lease, including during a mixed-version deployment.
    lock = get_redis_client().lock(
        "lock:paper_trade_auto", timeout=1800, sleep=0.5, blocking_timeout=600
    )
    if not lock.acquire():
        yield None
        return
    try:
        yield PaperTradeLease(lock)
    finally:
        try:
            lock.release()
        except RedisError:
            logger.warning("paper_trade_auto lease release unconfirmed")
