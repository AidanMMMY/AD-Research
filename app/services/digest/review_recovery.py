"""One in-process compensation while the scheduled digest owns its original inputs.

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


class DailyRecovery:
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

    def call(self, send, kind, instruction, data, models, shared_news, *, batch, stage):
        if self.receipt:
            return send(kind, instruction, data, models, shared_news)
        # Freeze the exact step, including any *validated* extraction for this batch.
        frozen = _freeze(data)
        try:
            return send(kind, instruction, data, models, shared_news)
        except json.JSONDecodeError:
            reason, wait = "invalid_json", 5
        except trial.ReviewUpstreamDelay as exc:
            reason, wait = "gateway", exc.seconds + 1
        self.receipt.update(batch=batch, stage=stage, cause=reason, status="deferred")
        try:
            if not 0 < wait <= 121 or not self._owned(wait):
                raise trial.TrialPaused("Review recovery not eligible")
            # One attempt per Shanghai day, shared by all batches and revisions.
            if not self.redis.set(
                f"digest:review:retry:v1:{self.day}", self.digest, nx=True, ex=172800
            ):
                raise trial.TrialPaused("Review recovery already reserved")
            time.sleep(wait)
            if not self._owned(0) or trial.preflight_blocked() or frozen != _freeze(data):
                raise trial.TrialPaused("Review recovery unavailable")
        except Exception:
            raise trial.TrialPaused("Review recovery deferred") from None

        self.receipt["status"] = "attempted"
        if reason == "invalid_json" and stage == "review":
            # Repeat the same frozen facts and checks, never the malformed response.
            instruction += (
                "上次输出未通过 JSON 解析。请重新独立复核，保留所有标准与逐项依据。"
                "reason 只写简短中文句子，避免英文引号、反斜杠、换行及大段引文。"
                "只返回一个合法 JSON 对象，检查双引号及括号是否闭合，不加尾逗号或说明。"
            )
        return send(kind, instruction, json.loads(frozen), models, shared_news)

    def validated(self, batch, stage):
        if self.receipt.get("batch") == batch and self.receipt.get("stage") == stage:
            self.receipt["status"] = "validated"
