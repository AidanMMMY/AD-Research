"""Use occasional title-first batches for verified long articles, never a new model call."""

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from datetime import UTC, timedelta

from sqlalchemy import func, or_, select

from app.services.news._model_loader import NewsArticle as N
from app.services.news.acceptance import admitted
from app.services.news.reading_evidence import ARTICLES, qualifies
from app.services.news.translation_calendar import calendar_conflict, calendar_proof
from app.services.news.translation_input import normalize_translation_text, translation_restriction
from app.services.news.translation_service import (
    _CHINESE_LANGUAGE_CODES,
    _version,
    translation_is_stale,
    translation_material,
)

_PREFIX = "news:zh:long:v1:"
_INDEX = _PREFIX + "due"
_TTL = 8 * 3600  # Survives one ordinary six-hour row backoff.
_MAX_PARTS = 64
_CHUNK = 1800
_SENTENCE = re.compile(r"(?<=[。！？])|(?<=[.!?])(?=[ \t])")


def enabled():
    return os.getenv("NEWS_TRANSLATION_LONG", "1") == "1"


def _tick(now):
    return now.toordinal() * 1440 + now.hour * 60 + now.minute


def slot(now):
    # ~6 slots/hour, rotating through the language lanes. Do not take a
    # body-first minute. Titles keep their usual key count and go first.
    return now.minute % 3 != 0 and _tick(now) % 7 == 0


def continuation(now):
    # The 180s hold starts after inference. A +3 minute slot would always
    # race that hold. +6 leaves another 180s, keeps the same body priority
    # minute class, and admits only existing checkpoints.
    return now.minute % 3 != 0 and _tick(now) % 7 == 6


def _epoch(now):
    return int(now.replace(tzinfo=UTC).timestamp())


def active(state, now):
    ids = state.zrangebyscore(_INDEX, _epoch(now) + 1, "+inf", start=0, num=160)
    if not isinstance(ids, (tuple, list)):
        return []
    return [int(i) for i in ids if isinstance(i, str) and re.fullmatch(r"[0-9]{1,18}", i)]


def candidates(db, now, resume):
    # Independent of the ordinary 280-row window. Check receipt, restrictions
    # and input hash in Python too, before sending and again under row lock.
    query = select(N.id, N.language, N.title_zh).where(
        N.published_at.between(now - timedelta(days=1), now),
        N.title_zh.is_not(None),
        N.duplicate_of.is_(None),
        N.translation_attempts < 5,
        admitted(N),
        func.lower(func.coalesce(N.language, "und")).notin_(_CHINESE_LANGUAGE_CODES),
        or_(N.translated_zh.is_(None), N.full_content_fetched_at > N.translation_generated_at),
        N.engagement["reading_check"]["result"].as_string().in_(ARTICLES),
        func.length(N.full_content).between(3001, 9999),
    )
    pending = {}
    if resume:
        rows = {r.id: r for r in db.execute(query.where(N.id.in_(resume)))}
        pending = {i: rows[i] for i in resume if i in rows}
    if not slot(now):
        return pending
    # Leave time to finish a new article within the 24h window.
    fresh = query.where(N.published_at >= now - timedelta(hours=22))
    if resume:
        fresh = fresh.where(N.id.notin_(resume))
    if (now.hour * 60 + now.minute) % 2:
        fresh = fresh.order_by(N.published_at, N.id)
    else:
        fresh = fresh.order_by(N.published_at.desc(), N.id.desc())
    # Keep a moving slice so a run of restricted or unsplittable articles
    # at either edge cannot block the entire day's middle.
    upper = now - timedelta(hours=(_tick(now) // 7) % 22)
    rotating = fresh.where(N.published_at.between(upper - timedelta(hours=1), upper))
    new_rows = [*db.execute(rotating.limit(12)), *db.execute(fresh.limit(12))]
    fresh = {r.id: r for r in new_rows}
    # Half of base slots prefer untouched articles even with many resumes.
    # The others and all offset slots prefer the least recently advanced.
    return fresh | pending if (_tick(now) // 7) % 3 == 2 else pending | fresh


def _fingerprint(row):
    data = (_version(row, allow_summary=False), row.importance, row.published_at, row.url)
    return hashlib.sha256(json.dumps(data, default=str).encode()).hexdigest()


def _eligible(row):
    return (
        row.title_zh is not None
        and row.translation_attempts < 5
        and (not row.translated_zh or translation_is_stale(row))
        and qualifies(row)
        and not translation_restriction(row)
        and translation_material(row)[0] == "full_field"
    )


def split(text):
    """Return translatable fragments and their original line separators. Never slice a number."""
    parts = []
    for line in text.split("\n"):
        line = line.strip()
        sep = "\n" if parts else ""
        if not line:
            parts.append((sep, ""))
            continue
        while len(line) > _CHUNK:
            end = max((m.start() for m in _SENTENCE.finditer(line, 0, _CHUNK)), default=0)
            if not end:
                return []
            parts.append((sep, line[:end]))
            line = line[end:].strip()
            sep = " "
        parts.append((sep, line))
    # Empty lines are separators, not model inputs. Retain their original
    # indices for checkpoint compatibility and exact paragraph reconstruction.
    segments = [value for _, value in parts if value]
    if not 1 <= len(segments) <= _MAX_PARTS or any(
        not re.search(r"[^\W\d_]", value) for value in segments
    ):
        return []
    return parts


@dataclass
class Plan:
    row_id: int
    version: str
    lang: str
    raw: str
    original: str
    parts: list
    calendar_allowed: bool
    sent: dict = field(default_factory=dict)
    good: dict = field(default_factory=dict)
    failure: str | None = None
    rejected_part: tuple | None = None
    missing: bool = False
    complete: bool = False
    issues: list = field(default_factory=list)

    @property
    def key(self):
        return f"b{self.row_id}"

    def current(self, row):
        return _eligible(row) and self.version == _fingerprint(row)

    def _check(self, original, value, reject):
        reason = reject(original, value)
        if reason and not (
            reason == "numbers"
            and self.calendar_allowed
            and calendar_proof(original, value, self.lang, reject, periods=True)
        ):
            return reason
        if len(value.splitlines()) != 1 or (
            len(original) >= 100 and len(value) * 8 < len(original)
        ):
            return "length"
        if re.search(r"[⟦⟧\x00\ud800-\udfff]", value):
            return "markup"
        if calendar_conflict(original, value, self.lang, periods=True):
            return "numbers"
        return None

    def prepare(self, state, reject, capacity, keys):
        saved = {}
        cached = state.get(_PREFIX + str(self.row_id))
        if isinstance(cached, str) and len(cached) <= 100_000:
            try:
                payload = json.loads(cached)
            except ValueError:
                payload = None
            if isinstance(payload, dict) and payload.get("version") == self.version:
                if isinstance(payload.get("good"), dict):
                    saved = payload["good"]
        for index, (_, value) in enumerate(self.parts):
            if not value:
                continue
            k = f"{self.key}p{index}"
            if k in saved and not self._check(value, saved[k], reject):
                self.good[k] = saved[k]
                continue
            # Include JSON key overhead in the input budget.
            cost = len(json.dumps({k: value}, ensure_ascii=False))
            if len(self.sent) == keys or cost > capacity:
                capacity = 0
                continue
            self.sent[k] = value
            capacity -= cost
        return bool(self.sent)

    def collect(self, decoded, protected, unprotect, reject, stats, numbers):
        for key, raw in self.sent.items():
            if key not in decoded:
                stats["long_parts_missing"] += 1
                self.issues.append("missing")
                self.missing = True
                continue
            value = decoded.pop(key)
            clean = unprotect(protected.get(key), value)
            if isinstance(clean, str):
                clean = clean.strip()
            reason = (
                "numbers"
                if clean is None and isinstance(value, str)
                else self._check(raw, clean, reject)
            )
            if reason:
                stats["long_parts_rejected"] += 1
                # Existing first-error counters count a logical body only once.
                # Separate fragment counters retain every veto, never the text.
                if reason != "numbers":
                    cause = "other"
                elif clean is None:
                    cause = "wrapper"
                elif calendar_conflict(raw, clean, self.lang, periods=True):
                    cause = "calendar"
                else:
                    left, right = numbers(raw), numbers(clean)
                    if len(left) != len(right):
                        cause = "added" if len(left) < len(right) else "missing"
                    else:
                        cause = "literal" if left == right else "changed"
                stats["long_veto_" + cause] += 1
                self.issues.append(reason)
                if not self.failure or reason == "numbers":
                    self.failure = reason
                    self.rejected_part = (raw, clean)
            else:
                stats["long_parts_passed"] += 1
                self.good[key] = clean
        # Recheck the entire version, including earlier checkpoints.
        merged = []
        for index, (sep, raw) in enumerate(self.parts):
            merged.append(sep)
            if not raw:
                continue
            value = self.good.get(f"{self.key}p{index}")
            if value is None or self._check(raw, value, reject):
                return
            merged.append(value)
        self.complete = True
        decoded[self.key] = "".join(merged)

    def allow_quick_resume(self, state):
        # One short local hold per article version, never clear any existing
        # row/provider pause. An invalid envelope is not a partial translation.
        return (
            len(self.good) >= 4
            and 1 <= len(self.issues) <= 2
            and set(self.issues) <= {"numbers", "missing"}
            and state.set(_PREFIX + f"retried:{self.row_id}:{self.version}", "1", nx=True, ex=86400)
        )

    def save(self, state, now):
        # Only per-segment passes. Never cache the original, failed responses,
        # unvalidated model output, or expose a draft on the article.
        with state.pipeline() as pipe:
            pipe.set(
                _PREFIX + str(self.row_id),
                json.dumps({"version": self.version, "good": self.good}, ensure_ascii=False),
                ex=_TTL,
            )
            pipe.zremrangebyscore(_INDEX, "-inf", _epoch(now))
            pipe.zadd(_INDEX, {str(self.row_id): _epoch(now) + _TTL})
            pipe.expire(_INDEX, _TTL)
            pipe.execute()

    def forget(self, state):
        with state.pipeline() as pipe:
            pipe.delete(_PREFIX + str(self.row_id))
            pipe.zrem(_INDEX, str(self.row_id))
            pipe.execute()


def pick(
    db,
    state,
    ids,
    locks,
    redis_lock,
    decode,
    reject,
    used,
    keys,
    recovery_enabled,
    *,
    resume_only=False,
):
    if used >= 3600 or not ids:
        return None
    rows = {
        r.id: r
        for r in db.scalars(
            select(N).where(N.id.in_(ids[:24])).execution_options(populate_existing=True)
        )
    }
    for i in ids:
        row = rows.get(i)
        if row is None or not _eligible(row):
            continue
        original = (
            normalize_translation_text(decode(row.full_content))
            .replace("\r\n", "\n")
            .replace("\r", "\n")
        )
        parts = split(original)
        if not parts:
            continue
        lang = (row.language or "und").lower().split("-")[0]
        # Named-month translations can use the established deterministic proof.
        # Never bypass the independent review required for high importance.
        calendar_allowed = (
            recovery_enabled
            and (row.importance or 0) < 4
            and os.getenv("NEWS_TRANSLATION_CALENDAR", "1") == "1"
        )
        plan = Plan(
            i, _fingerprint(row), lang, row.full_content.strip(), original, parts, calendar_allowed
        )
        if not plan.prepare(state, reject, min(2800, 3600 - used), min(keys, 12)):
            continue
        if resume_only and not plan.good:
            # A changed version or expired payload must await normal admission.
            continue
        if locks.enter_context(redis_lock(f"news_translate:{i}", expire_seconds=150)):
            return plan
    return None
