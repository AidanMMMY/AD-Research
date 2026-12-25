"""Best-effort scheduler evidence. A returned function does not imply any business writes."""

import contextlib
import time
from datetime import UTC, datetime
from threading import Lock
from zoneinfo import ZoneInfo

from apscheduler.events import (
    EVENT_JOB_ERROR,
    EVENT_JOB_EXECUTED,
    EVENT_JOB_MAX_INSTANCES,
    EVENT_JOB_MISSED,
    EVENT_JOB_SUBMITTED,
)

_SHANGHAI = ZoneInfo("Asia/Shanghai")
EVENTS = {
    EVENT_JOB_SUBMITTED: "submitted",
    EVENT_JOB_EXECUTED: "returned",
    EVENT_JOB_ERROR: "raised",
    EVENT_JOB_MISSED: "missed",
    EVENT_JOB_MAX_INSTANCES: "busy",
}
PREFIX = "ad_research:scheduler:activity:"
TTL = 8 * 86400


class SchedulerActivity:
    """Coalesce events in memory, then batch with the existing leader heartbeat.

    Only registered startup IDs are accepted. Never store callback arguments,
    dynamic retry IDs, return values or exceptions. No network I/O in listeners.
    """

    def __init__(self):
        self._lock = Lock()
        self._ids = frozenset()
        self._pending = {}

    def attach(self, scheduler):
        self._ids = frozenset(job.id for job in scheduler.get_jobs())
        with contextlib.suppress(ValueError):
            scheduler.remove_listener(self.record)
        scheduler.add_listener(self.record, sum(EVENTS))

    def record(self, event):
        if event.job_id not in self._ids or event.code not in EVENTS:
            return
        now = int(time.time())
        day = datetime.fromtimestamp(now, UTC).astimezone(_SHANGHAI).date().isoformat()
        with self._lock:
            key = day, event.job_id, EVENTS[event.code]
            count = self._pending.get(key, (0, 0))[0]
            self._pending[key] = count + 1, now

    def flush(self, redis):
        with self._lock:
            pending, self._pending = self._pending, {}
        if not pending:
            return
        # Do not replay an ambiguous timeout. ETL logs remain authoritative for writes.
        with redis.pipeline(transaction=False) as pipe:
            hashes = set()
            for (day, job_id, state), (count, at) in pending.items():
                key = PREFIX + day
                hashes.add(key)
                pipe.hincrby(key, job_id + ":" + state, count)
                pipe.hset(key, job_id + ":" + state + "_at", at)
            for key in hashes:
                pipe.expire(key, TTL)
            pipe.execute()


activity = SchedulerActivity()
