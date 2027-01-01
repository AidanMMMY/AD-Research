"""One in-process compensation while the scheduled report owns its original inputs.

No documents, responses or lease tokens are stored in Redis. A new process
cannot reconstruct this checkpoint from a partial digest or current feeds.
"""

import hashlib
import json
import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from app.core.redis_client import current_lock_token, get_redis_client
from app.services.llm import trial

_SH = ZoneInfo("Asia/Shanghai")
_LOCK = "lock:daily_digest"


def _freeze(value):
    # Order is part of the input: a changed batch order must invalidate the snapshot.
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _today():
    return datetime.now(_SH).date()


def syntax_issue(error):
    """Finite labels only. Decoder messages, source text and error excerpts stay local."""
    for prefix, label in (
        ("Unterminated string", "unterminated_string"),
        ("Invalid control character", "control_character"),
        ("Invalid ", "escape"),
        ("Expecting ',' delimiter", "comma"),
        ("Expecting ':' delimiter", "colon"),
        ("Expecting property name", "property"),
        ("Extra data", "extra_data"),
        ("Expecting value", "value"),
    ):
        if error.msg.startswith(prefix):
            return label
    return "other"


class _Recovery:
    retry_gateway = False

    def ensure_current(self):
        if not self.receipt:
            return
        try:
            if self._owned(0):
                return
        except Exception:
            pass
        self.receipt["status"] = "deferred"
        raise trial.TrialPaused("Review checkpoint expired")

    def call(self, send, kind, instruction, data, models, shared_news, *, batch, stage):
        if self.receipt:
            self.ensure_current()
            return send(kind, instruction, data, models, shared_news)
        # Freeze the exact step, including any *validated* extraction for this batch.
        frozen = _freeze(data)
        try:
            return send(kind, instruction, data, models, shared_news)
        except json.JSONDecodeError as exc:
            reason, wait = "invalid_json", 5
            self.receipt["json_issue"] = syntax_issue(exc)
        except trial.ReviewUpstreamDelay as exc:
            if not self.retry_gateway:
                raise
            reason, wait = "gateway", exc.seconds + 1
        self.receipt.update(batch=batch, stage=stage, cause=reason, status="deferred")
        try:
            if not 0 < wait <= 121 or not self._owned(wait):
                raise trial.TrialPaused("Review recovery not eligible")
            # One reservation across all batches, even if another worker takes the lock.
            if not self.redis.set(self.retry_key, self.digest, nx=True, ex=172800):
                raise trial.TrialPaused("Review recovery already reserved")
            time.sleep(wait)
            if not self._owned(0) or trial.preflight_blocked() or frozen != _freeze(data):
                raise trial.TrialPaused("Review recovery unavailable")
        except Exception:
            raise trial.TrialPaused("Review recovery deferred") from None

        self.receipt["status"] = "attempted"
        if reason == "invalid_json":
            # Repeat the same frozen facts and checks, never the malformed response.
            field = "reason" if stage == "review" else "finding"
            instruction += (
                "上次输出未通过 JSON 解析。请重新独立复核，保留所有标准与逐项依据。"
                f"{field} 只写简短中文句子，避免英文引号、反斜杠、换行及大段引文。"
                "只返回一个合法 JSON 对象，检查双引号及括号是否闭合，不加尾逗号或说明。"
            )
        return send(kind, instruction, json.loads(frozen), models, shared_news)

    def validated(self, batch, stage):
        self.ensure_current()
        if self.receipt.get("batch") == batch and self.receipt.get("stage") == stage:
            self.receipt["status"] = "validated"


class DailyRecovery(_Recovery):
    retry_gateway = True

    @classmethod
    def capture(cls, ctx, rows, shared_news):
        if (
            os.getenv("DIGEST_REVIEW_RECOVERY", "1") != "1"
            or trial.request_kind() != "digest"
            or not trial.workflows()
            or getattr(ctx, "report_date", None) != _today()
            or not ctx.window_end.tzinfo
            or ctx.window_end.astimezone(_SH).date() != ctx.report_date
        ):
            return None
        try:
            redis = get_redis_client()
            lease = current_lock_token("daily_digest")
            if lease and redis.get(_LOCK) == lease:
                return cls(ctx, rows, shared_news, redis, lease)
        except Exception:
            # A missing checkpoint disables only compensation, not the initial review.
            pass
        return None

    def __init__(self, ctx, rows, shared_news, redis, lease):
        self.day = ctx.report_date
        self.retry_key = f"digest:review:retry:v1:{self.day}"
        self.redis = redis
        self.lease = lease
        self.snapshot = _freeze([ctx.window_end.isoformat(), rows, shared_news])
        self.digest = hashlib.sha256(self.snapshot.encode()).hexdigest()
        self.receipt = {}

    def inputs(self):
        _, rows, shared = json.loads(self.snapshot)
        return rows, shared

    def matches(self, ctx, rows, shared_news):
        return self._owned(0) and self.snapshot == _freeze(
            [ctx.window_end.isoformat(), rows, shared_news]
        )

    def _owned(self, wait):
        return (
            self.day == _today()
            and trial.request_kind() == "digest"
            and trial.workflows()
            and os.getenv("DIGEST_REVIEW_RECOVERY", "1") == "1"
            and current_lock_token("daily_digest") == self.lease
            and self.redis.get(_LOCK) == self.lease
            and self.redis.ttl(_LOCK) > wait + 240
            and hashlib.sha256(self.snapshot.encode()).hexdigest() == self.digest
        )


class RadarRecovery(_Recovery):
    """Only same-day, first-edition month/quarter jobs with a live scheduler lease."""

    @classmethod
    def capture(cls, payload, rows):
        day = _today()
        period = payload.get("period")
        if (
            period not in ("month", "quarter")
            or day.day != 1
            or (period == "quarter" and day.month not in (1, 4, 7, 10))
            or payload.get("cutoff") != day.isoformat()
            or payload.get("archive") is not False
            or "review" in payload
            or payload.get("version") != 1
            or os.getenv("RADAR_REVIEW_RECOVERY", "1") != "1"
            or not trial.workflows()
            or trial.request_kind()
        ):
            return None
        try:
            lock = period + "ly_opportunity_radar"
            lease = current_lock_token(lock)
            if lease:
                job = cls(day, period, lock, lease, payload, rows)
                if job._owned(0):
                    return job
        except Exception:
            # A checkpoint failure never grants an extra call.
            pass
        return None

    def __init__(self, day, period, lock, lease, payload, rows):
        self.day = day
        self.lock = lock
        self.lease = lease
        self.redis = get_redis_client()
        self.retry_key = f"radar:review:retry:v1:{period}:{day}"
        self.payload = payload
        self.rows = rows
        self.snapshot = _freeze([payload, rows])
        self.digest = hashlib.sha256(self.snapshot.encode()).hexdigest()
        self.receipt = {}

    def _owned(self, wait):
        return (
            self.day == _today()
            and not trial.request_kind()
            and trial.workflows()
            and os.getenv("RADAR_REVIEW_RECOVERY", "1") == "1"
            and current_lock_token(self.lock) == self.lease
            and self.redis.get("lock:" + self.lock) == self.lease
            and self.redis.ttl("lock:" + self.lock) > wait + 240
            and not self.redis.exists(_LOCK)
            and self.snapshot == _freeze([self.payload, self.rows])
            and hashlib.sha256(self.snapshot.encode()).hexdigest() == self.digest
        )
