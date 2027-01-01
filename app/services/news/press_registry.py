"""A directory entry is not a feed. Count only explicitly attributed channels."""

import json
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path

from sqlalchemy import func, select

from app.models.etl import ETLLog
from app.services.news._model_loader import NewsArticle as A
from app.services.news.reading_evidence import ARTICLES, eligible

MAPPING = {
    "香港特区政府新闻公报": ("hk_isd_zh",),
    "人民网": ("cn_people_it", "cn_people_scitech", "cn_people_energy"),
    "新华网": ("xinhua_rss",),
    "中国新闻网": (
        "chinanews_finance",
        "global_cns_world",
        "global_cns_culture",
        "global_cns_society",
    ),
}


@lru_cache(maxsize=1)
def directory():
    return json.loads(
        Path(__file__).with_name("cn_press_registry.json").read_text(encoding="utf-8")
    )


@lru_cache(maxsize=1)
def _checks():
    return json.loads(
        Path(__file__).with_name("press_checks_20270101.json").read_text(encoding="utf-8")
    )


def _reviewed(db, now):
    latest = {}
    for data in db.scalars(
        select(ETLLog.extra_data)
        .where(
            ETLLog.job_name == "news_provincial_probe", ETLLog.end_time >= now - timedelta(days=7)
        )
        .order_by(ETLLog.end_time.desc())
        .limit(42)
    ):
        for name, check in (data or {}).get("press", {}).items():
            latest.setdefault(name, check)
    entries = []
    digests = set()
    for original in directory()["entries"]:
        entry = original.copy()
        name = entry["name"]
        if (entry.get("party") or entry["kind"] == "中央新闻单位") and name in _checks():
            entry.update(_checks()[name])
            if name in latest:
                entry["server"] = latest[name]
            check = entry.get("server") or {}
            if digest := check.get("digest"):
                entry["repeated"] = digest in digests
                digests.add(digest)
        entries.append(entry)
    return entries


def snapshot(db):
    """Single bounded aggregation on demand. No discovery traffic or automatic enrollment."""
    now = datetime.now(UTC)
    end = now.replace(tzinfo=None)
    codes = [c for channels in MAPPING.values() for c in channels]
    kind = A.engagement["reading_check"]["result"].as_string()
    passed = eligible(A) & kind.in_(ARTICLES)
    query = (
        select(
            A.source,
            func.count(A.id),
            func.count(A.id).filter(passed),
            func.count(A.id).filter(kind.is_(None)),
            func.count(A.id).filter(kind == "flash"),
        )
        .where(
            A.published_at >= end - timedelta(days=7),
            A.published_at < end,
            A.fetched_at <= end,
            A.source.in_(codes),
            A.duplicate_of.is_(None),
        )
        .group_by(A.source)
    )
    counts = {
        code: {"seen": seen, "accepted": accepted, "missing": missing, "short": short}
        for code, seen, accepted, missing, short in db.execute(query)
    }
    return {
        **directory(),
        "entries": _reviewed(db, now),
        "at": now.isoformat(timespec="seconds"),
        "channels": {
            name: [
                {"source": c, **counts.get(c, {"seen": 0, "accepted": 0, "missing": 0, "short": 0})}
                for c in channels
            ]
            for name, channels in MAPPING.items()
        },
    }
