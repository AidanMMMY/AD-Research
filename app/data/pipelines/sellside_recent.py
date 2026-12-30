"""Two bounded publication-date snapshots independent of historical symbol rotation."""

import os
import re
from collections import Counter
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select, tuple_
from sqlalchemy.dialects.postgresql import insert

from app.core.database import SessionLocal
from app.core.etl_log_helper import record_etl
from app.core.redis_client import get_redis_client, redis_lock
from app.models.etf import ETFInfo
from app.models.research_report import ResearchReport

ZONE = ZoneInfo("Asia/Shanghai")
URL = "https://reportapi.eastmoney.com/report/list"
LIMIT = 100
PAUSE = "sellside:eastmoney:pause"
MARKET = {"SHANGHAI": "SH", "SHENZHEN": "SZ", "BEIJING": "BJ"}


def _fetch(day):
    # Same stock directory and qType as stock_research_report_em. No PDF downloads.
    params = {
        "industryCode": "*",
        "industry": "*",
        "rating": "*",
        "ratingChange": "*",
        "qType": 0,
        "code": "",
        "orgCode": "",
        "rcode": "",
        "fields": "",
        "pageSize": LIMIT,
        "pageNo": 1,
        "p": 1,
        "pageNum": 1,
        "pageNumber": 1,
        "beginTime": (day - timedelta(days=1)).isoformat(),
        "endTime": day.isoformat(),
    }
    response = httpx.get(URL, params=params, timeout=12, follow_redirects=False, trust_env=False)
    response.raise_for_status()
    return response.json()


def defer_source(client, after):
    try:
        seconds = int(after)
    except (ValueError, TypeError):
        try:
            seconds = int((parsedate_to_datetime(after) - datetime.now(ZONE)).total_seconds()) + 1
        except (TypeError, ValueError, OverflowError):
            seconds = 0
    client.set(PAUSE, "1", ex=max(3600, seconds))


def _field(row, field, size, optional=False):
    value = row.get(field)
    if optional and value in (None, ""):
        return None
    if not isinstance(value, str) or not 0 < len(value.strip()) <= size or "\0" in value:
        raise ValueError(field)
    return value.strip()


def parse(row, day):
    code = _field(row, "stockCode", 6)
    market = MARKET[row["market"]]
    doc = _field(row, "infoCode", 32)
    if not re.fullmatch(r"[0-9]{6}", code) or not re.fullmatch(r"AP[0-9]{12,26}", doc):
        raise ValueError("identity")
    pub = datetime.fromisoformat(_field(row, "publishDate", 30)).date()
    if not day - timedelta(days=1) <= pub <= day:
        raise ValueError("publication")
    return {
        "ts_code": f"{code}.{market}",
        "name": _field(row, "stockName", 64),
        "title": _field(row, "title", 500),
        "org_name": _field(row, "orgSName", 128),
        "industry": _field(row, "indvInduName", 64, True),
        "rating": _field(row, "emRatingName", 32, True),
        "publish_date": pub,
        "source": "eastmoney",
        "pdf_url": f"https://pdf.dfcfw.com/pdf/H3_{doc}_1.pdf",
        "raw_payload": {
            "infoCode": doc,
            "publishDate": row["publishDate"],
            "method": "publication_window",
        },
    }


def store(db, body, day):
    rows = body["data"]
    hits = int(body["hits"])
    if (
        not isinstance(rows, list)
        or not len(rows) <= hits
        or len(rows) > LIMIT
        or (hits and not rows)
    ):
        raise ValueError("schema")
    stats = {
        "raw": len(rows),
        "hits": hits,
        "partial_page": hits > len(rows),
        "rejected": 0,
        "conflicts": 0,
    }
    exclusions = Counter()
    documents = {}
    conflicts = set()
    for raw in rows:
        try:
            item = parse(raw, day)
        except (KeyError, ValueError, TypeError, AttributeError):
            exclusions["invalid_record"] += 1
            continue
        key = item["ts_code"], item["title"], item["publish_date"]
        if key in documents and documents[key] != item:
            conflicts.add(key)
        documents[key] = item
    valid = dict(
        db.execute(
            select(ETFInfo.code, ETFInfo.name).where(
                ETFInfo.market == "A股",
                ETFInfo.instrument_type == "STOCK",
                ETFInfo.status == "active",
                ETFInfo.code.in_({key[0] for key in documents}),
            )
        ).all()
    )
    model = ResearchReport
    identity = (model.ts_code, model.title, model.publish_date)
    existing = {
        tuple(row[:3]): tuple(row[3:])
        for row in db.execute(
            select(*identity, model.org_name, model.pdf_url, model.rating).where(
                tuple_(*identity).in_(list(documents))
            )
        )
    }
    payload = []
    for key, item in documents.items():
        if key in conflicts:
            continue
        if item["name"] != valid.get(key[0]):
            exclusions["name_mismatch" if key[0] in valid else "inactive_or_missing"] += 1
            continue
        if key in existing:
            if existing[key] != (item["org_name"], item["pdf_url"], item["rating"]):
                conflicts.add(key)
            continue
        payload.append(item)
    stats["rejected"] = sum(exclusions.values())
    stats["exclusion_counts"] = dict(exclusions)
    stats["conflicts"] = len(conflicts)
    stats["existing"] = len(existing)
    dates = Counter()
    if payload:
        # Never touch an earlier observation or reset its as-of timestamp.
        stmt = insert(model).values(payload).on_conflict_do_nothing(index_elements=list(identity))
        dates.update(db.scalars(stmt.returning(model.publish_date)))
        db.commit()
    stats["inserted_dates"] = {d.isoformat(): n for d, n in dates.items()}
    result = {"written": sum(dates.values()), "per_source": {"eastmoney": stats}}
    if stats["rejected"] or conflicts or stats["partial_page"] or len(payload) != result["written"]:
        result["partial_reason"] = "excluded_or_incomplete"
    return result


@record_etl("sellside_recent", source="eastmoney")
def run():
    if os.getenv("SELLSIDE_RECENT_ENABLED", "0") != "1":
        return {"skipped": True, "skip_reason": "disabled"}
    with redis_lock("research_reports_daily", expire_seconds=180) as acquired:
        if not acquired:
            return {"skipped": True, "skip_reason": "collector_busy"}
        now = datetime.now(ZONE)
        client = get_redis_client()
        if client.exists(PAUSE):
            return {"skipped": True, "skip_reason": "source_cooldown"}
        key = f"sellside:recent:{now.date()}:{'am' if now.hour < 17 else 'pm'}"
        if not client.set(key, "1", ex=86400, nx=True):
            return {"skipped": True, "skip_reason": "already_attempted"}
        try:
            body = _fetch(now.date())
            with SessionLocal() as db:
                return store(db, body, now.date())
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            if code in (401, 403, 429):
                after = exc.response.headers.get("Retry-After", "")
                defer_source(client, after)
            return {"error": f"http_{code}"}
        except (ValueError, KeyError, TypeError, httpx.HTTPError) as exc:
            return {"error": type(exc).__name__}
