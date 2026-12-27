"""Bounded, process-local progress for the daily simulation, without account data."""

import json
from collections import Counter, defaultdict
from time import monotonic
from uuid import uuid4

from app.core.paper_trade_lease import PaperBudgetExpired, PaperLeaseLost, PaperQuoteTimeout


class PaperRunProgress:
    """One run across accounts. Count adapter operations, not provider HTTP traffic."""

    def __init__(self) -> None:
        self.run = uuid4().hex[:12]
        self.started = monotonic()
        self.next_report = self.started + 60
        self.counts: Counter[str] = Counter()
        self.quotes: dict[str, Counter[str]] = defaultdict(Counter)

    def __enter__(self):
        self._emit("started")
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if isinstance(exc, PaperQuoteTimeout):
            state = "quote_timeout"
        elif isinstance(exc, PaperBudgetExpired):
            state = "budget_exhausted"
        elif isinstance(exc, PaperLeaseLost):
            state = "lease_lost"
        elif exc_type:
            state = "failed"
        elif self.counts["account_errors"] or any(q["missing"] for q in self.quotes.values()):
            state = "partial"
        else:
            state = "finished"
        self._emit(state)

    @staticmethod
    def start_quote() -> float:
        return monotonic()

    def quote(self, stage: str, first_code: str, requested: int, priced: int | None, start: float):
        # Report the actual route, never the code, amount, owner or exception message.
        route = "crypto"
        if first_code.endswith((".SH", ".SZ")):
            route = "cn"
        elif first_code.endswith(".US"):
            route = "us"
        elif first_code.endswith(".HK"):
            route = "hk"
        stats = self.quotes[f"{stage}.{route}"]
        stats["calls"] += 1
        stats["requested"] += requested
        stats["priced"] += priced or 0
        stats["missing"] += requested - (priced or 0)
        stats["errors"] += int(priced is None)
        stats["ms"] += round((monotonic() - start) * 1000)
        self.tick()

    def tick(self) -> None:
        now = monotonic()
        if now >= self.next_report:
            self.next_report = now + 60
            self._emit("running")

    def _emit(self, state: str) -> None:
        report = {
            "run": self.run,
            "state": state,
            "elapsed_s": int(monotonic() - self.started),
            "counts": dict(self.counts),
            "quotes": dict(self.quotes),
        }
        try:
            print("[paper-progress]", json.dumps(report, separators=(",", ":")), flush=True)
        except (OSError, ValueError):
            # Diagnostics must not prevent execution or mask a lease failure.
            pass
