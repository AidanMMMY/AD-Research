"""A directory entry is not a feed. Count only explicitly attributed channels."""

import json
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path

from sqlalchemy import func, select

from app.services.news._model_loader import NewsArticle as A
from app.services.news.reading_evidence import ARTICLES, eligible

MAPPING = {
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
        "at": now.isoformat(timespec="seconds"),
        "channels": {
            name: [
                {"source": c, **counts.get(c, {"seen": 0, "accepted": 0, "missing": 0, "short": 0})}
                for c in channels
            ]
            for name, channels in MAPPING.items()
        },
    }
