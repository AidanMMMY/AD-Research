"""Renew the scheduled paper-trade lock only while its owner makes progress."""

import logging
from collections.abc import Callable, Iterator
from concurrent.futures import Future, wait
from contextlib import contextmanager
from threading import Lock as ThreadLock
from threading import Thread
from time import monotonic
from typing import TypeVar

from redis.exceptions import RedisError
from redis.lock import Lock

from app.core.redis_client import get_redis_client

logger = logging.getLogger(__name__)


class PaperLeaseLost(RuntimeError):
    """Stop the entire scheduled batch, even if there are more accounts."""


class PaperBudgetExpired(RuntimeError):
    """End a partial simulation without retrying it or claiming lock loss."""


class PaperQuoteTimeout(PaperBudgetExpired):
    """A blocking provider must not hold the scheduler or place a late order."""


_T = TypeVar("_T")
_QUOTE_WAIT_SECONDS = 90
_quote_slot = ThreadLock()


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

    def read_quote(self, read: Callable[[], _T]) -> _T:
        """Only a read-only adapter belongs here, never a DB session or fill callback."""
        self.check_budget()
        if not _quote_slot.acquire(blocking=False):
            raise PaperQuoteTimeout("Prior scheduled quote still pending")
        future: Future[_T] = Future()

        def run() -> None:
            try:
                result = read()
            except BaseException as exc:
                _quote_slot.release()
                future.set_exception(exc)
            else:
                _quote_slot.release()
                future.set_result(result)

        try:
            # At most one outstanding adapter, even across scheduled runs. A hung
            # library cannot keep the process alive during a later normal restart.
            Thread(target=run, name="paper-quote", daemon=True).start()
        except BaseException:
            _quote_slot.release()
            raise
        timeout = min(_QUOTE_WAIT_SECONDS, max(0, self._deadline - monotonic()))
        done, _ = wait([future], timeout=timeout)
        self.check_budget()
        if not done:
            raise PaperQuoteTimeout("Scheduled quote wait expired")
        return future.result()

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
