"""Short-lived observations from the in-process news scheduler, never personal reads.

One serving scheduler per deployment. A restart intentionally starts an empty
window. Keep only IDs in memory, then read public titles by primary key.
"""

from collections import deque
from contextlib import contextmanager
from datetime import UTC, datetime
from threading import Lock
from time import time

from sqlalchemy import select

from app.services.news._model_loader import NewsArticle as N

WINDOW = 900
LEASE = 120


class Newsroom:
    def __init__(self):
        self._lock = Lock()
        self._calls = {}
        self._recent = deque(maxlen=96)

    @contextmanager
    def working(self, kind, ids):
        token = object()
        with self._lock:
            self._calls[token] = (time(), kind, tuple(ids)[:8])
        try:
            yield
        finally:
            with self._lock:
                self._calls.pop(token, None)

    def committed(self, kind, ids):
        at = time()
        with self._lock:
            for article_id in ids:
                self._recent.appendleft((at, kind, article_id))

    def snapshot(self, db):
        now = time()
        with self._lock:
            running = [
                (at, kind, key)
                for at, kind, ids in reversed(self._calls.values())
                if 0 <= now - at < LEASE
                for key in ids
            ]
            completed = [r for r in self._recent if 0 <= now - r[0] < WINDOW]
        events = []
        # A batch should not bury all the other sources and stages.
        per_kind = {}
        seen = set()
        for at, kind, key in running + completed:
            if (kind, key) in seen or per_kind.get(kind, 0) >= 4:
                continue
            seen.add((kind, key))
            per_kind[kind] = per_kind.get(kind, 0) + 1
            events.append((at, kind, key))
        titles = {}
        if events:
            titles = {
                r.id: r
                for r in db.execute(
                    select(N.id, N.title, N.title_zh, N.source).where(
                        N.id.in_({e[2] for e in events}), N.duplicate_of.is_(None)
                    )
                )
            }
        return {
            "observed_at": datetime.fromtimestamp(now, UTC).isoformat(),
            "items": [
                {
                    "id": key,
                    "kind": kind,
                    "at": datetime.fromtimestamp(at, UTC).isoformat(),
                    "title": (titles[key].title_zh or titles[key].title)[:240],
                    "source": titles[key].source,
                }
                for at, kind, key in events
                if key in titles
            ][:12],
        }


desk = Newsroom()
