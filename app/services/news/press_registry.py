"""A directory entry is not a feed. Count only explicitly attributed channels."""

import json
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path

from sqlalchemy import func, select, text

from app.models.etl import ETLLog
from app.services.news import press_queue
from app.services.news._model_loader import NewsArticle as A
from app.services.news.press_discovery import ROOTS
from app.services.news.press_sampling import PAPERS
from app.services.news.reading_evidence import ARTICLES, eligible

MAPPING = {
    "中国科学院": ("cn_cas_yx", "cn_cas_office"),
    "天津政务网": ("cn_tj_gov",),
    "中央社会工作部": ("cn_zyshgzb",),
    "香港特区政府新闻公报": ("hk_isd_zh",),
    "国家能源局": ("cn_nea",),
    "国家统计局": ("stats_gov",),
    "界面新闻": ("jiemian",),
    "财联社": ("cls",),
    "第一财经": ("wechat_yicai",),
    "中国新闻周刊": ("wechat_xinwenzhoukan",),
    "每日经济新闻": ("wechat_nbd",),
    "南方周末": ("wechat_nanfangzhoumo",),
    "南风窗杂志": ("wechat_nanfengchuang",),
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
        .limit(64)
    ):
        for name, check in (data or {}).get("press", {}).items():
            latest.setdefault(name, check)
    intake = press_queue.receipts(db, now)
    entries = []
    digests = set()
    for original in directory()["entries"]:
        entry = original.copy()
        name = entry["name"]
        if name in press_queue.targets():
            front, source = press_queue.targets()[name]
            entry["candidate"] = {"front": front, "source": source}
            if name in intake:
                entry["intake"] = intake[name]
        if (entry.get("party") or entry["kind"] == "中央新闻单位") and name in _checks():
            entry.update(_checks()[name])
        if name in ROOTS or name in PAPERS:
            entry["scheduled"] = True
        if name in ROOTS or (entry.get("party") or entry["kind"] == "中央新闻单位"):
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
    verified = eligible(A)
    passed = verified & kind.in_(ARTICLES)
    # The reporting day is the original ingestion day, not today's re-check date.
    day = (
        func.date(A.fetched_at, "+8 hours")
        if db.get_bind().dialect.name == "sqlite"
        else func.date(A.fetched_at + text("interval '8 hours'"))
    )
    first = (end + timedelta(hours=8)).date() - timedelta(days=6)
    query = (
        select(
            A.source,
            day,
            func.count(A.id),
            func.count(A.id).filter(passed),
            func.count(A.id).filter(kind.is_(None)),
            func.count(A.id).filter((kind == "flash") & verified),
        )
        .where(
            A.published_at >= end - timedelta(days=7),
            A.published_at < end,
            A.fetched_at <= end,
            A.source.in_(codes),
            A.duplicate_of.is_(None),
        )
        .group_by(A.source, day)
    )
    counts = {
        code: {"source": code, "seen": 0, "accepted": 0, "missing": 0, "short": 0, "days": 0}
        for code in codes
    }
    for code, fetched, seen, accepted, missing, short in db.execute(query):
        record = counts[code]
        for key, value in (
            ("seen", seen),
            ("accepted", accepted),
            ("missing", missing),
            ("short", short),
        ):
            record[key] += value
        if accepted and fetched and str(fetched) >= first.isoformat():
            record["days"] += 1
    from app.services.news.wire_line import matching_ids

    counts["cls"]["single"] = len(
        matching_ids(
            db,
            A,
            A.published_at >= end - timedelta(days=7),
            A.published_at < end,
            A.fetched_at <= end,
        )
    )
    return {
        **directory(),
        "entries": _reviewed(db, now),
        "at": now.isoformat(timespec="seconds"),
        "channels": {name: [counts[c] for c in channels] for name, channels in MAPPING.items()},
    }
