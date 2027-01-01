"""Recognize complete one-line dispatches for reading, independently of research admission."""

import hashlib
import re
from datetime import UTC, timedelta

from sqlalchemy import select
from sqlalchemy.orm import load_only

_DATELINE = re.compile(r"财联社(\d{1,2})月(\d{1,2})日电[，,：:]\s*\S.+[。！？][”）]?$")
_INCOMPLETE = re.compile(
    r"…|\.{3}|付费|解锁全文|VIP|阅读全文|点击查看|查看详情|详见|下转|接上|订阅后|"
    r"登录后|会员专享|展开剩余|https?://|[<>]|[\r\n]",
    re.I,
)


def single_dispatch(row):
    """A specific wire format, never a general exception for short articles or duplicate titles."""
    if row.source != "cls":
        return False
    meta = row.engagement or {}
    if (
        not isinstance(meta, dict)
        or meta.get("reading_hold")
        or meta.get("feed_only_reason")
        or meta.get("feed_text_kind")
    ):
        return False
    extra = meta.get("extra")
    if not isinstance(extra, dict) or str(extra.get("cls_type")) != "-1":
        return False
    key = str(getattr(row, "source_id", "") or "")
    if not re.fullmatch("[1-9][0-9]*", key) or row.url != f"https://www.cls.cn/detail/{key}":
        return False
    title = row.title or ""
    m = _DATELINE.fullmatch(title)
    if (
        not m
        or len(title) > 500
        or _INCOMPLETE.search(title)
        or not row.published_at
        or row.ai_cleanup_status
    ):
        return False
    ts = row.published_at
    local = (ts.astimezone(UTC) if ts.tzinfo else ts) + timedelta(hours=8)
    if (local.month, local.day) != tuple(map(int, m.groups())):
        return False
    kind = extra.get("cls_payload")
    if kind == "title":
        if row.body or row.full_content or row.summary:
            return False
    elif (
        kind not in ("content", None)
        or row.body != title
        or row.full_content != title
        or row.summary not in (None, "", title)
    ):
        return False
    # Older collectors retained both copies but not which upstream field supplied them.
    # Never turn those rows into newly signed research evidence.
    receipt = meta.get("reading_check")
    if receipt is None:
        return True
    return (
        isinstance(receipt, dict)
        and receipt.get("result") in ("title_echo", "wire_line")
        and receipt.get("stage") == "ingest"
        and not receipt.get("signals")
        and receipt.get("sha256") == hashlib.sha256(title.encode()).hexdigest()
    )


def matching_ids(db, model, *scope):
    """One bounded read, including deferred fields only for possible single-line wires."""
    query = (
        select(model)
        .options(
            load_only(
                model.id,
                model.source,
                model.source_id,
                model.url,
                model.engagement,
                model.title,
                model.body,
                model.full_content,
                model.summary,
                model.ai_cleanup_status,
                model.published_at,
            )
        )
        .where(
            *scope,
            model.source == "cls",
            model.duplicate_of.is_(None),
            model.title.startswith("财联社"),
            (model.body == model.title) | model.body.is_(None),
        )
    )
    return {a.id for a in db.scalars(query.execution_options(yield_per=100)) if single_dispatch(a)}
