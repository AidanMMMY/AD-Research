"""Optional Tushare report_rc metadata. No forecasts, PDF or model requests.

Reference: https://tushare.pro/document/2?doc_id=292
"""

from __future__ import annotations

import os
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.redis_client import get_redis_client
from app.models.research_report import ResearchReport

SOURCE = "tushare_report_rc"
FIELDS = ("ts_code", "name", "report_date", "report_title", "org_name", "rating")
MAX_ROWS = 3000


def _fetch(day: date, token: str) -> dict:
    # The legacy SDK uses HTTP. Only this fixed HTTPS origin may receive credentials.
    with httpx.Client(timeout=12, follow_redirects=False, trust_env=False) as client:
        response = client.post(
            "https://api.tushare.pro/",
            json={
                "api_name": "report_rc",
                "token": token,
                "params": {"report_date": day.strftime("%Y%m%d")},
                "fields": ",".join(FIELDS),
            },
        )
        response.raise_for_status()
        body = response.json()
    if body.get("code") != 0:
        raise ValueError("supplier rejected request")
    return body["data"]


def normalize(payload: dict, day: date) -> tuple[list[dict], dict]:
    fields, items = payload["fields"], payload["items"]
    if not isinstance(items, list) or len(items) > MAX_ROWS or set(fields) != set(FIELDS):
        raise ValueError("unexpected directory schema")
    records = {}
    ambiguous = set()
    skipped = 0
    for values in items:
        row = dict(zip(fields, values, strict=True))
        if any(v is not None and not isinstance(v, str) for v in values):
            skipped += 1
            continue
        code, name, publication, title, org, rating = ((row[key] or "").strip() for key in FIELDS)
        if not (
            re.fullmatch(r"[0-9]{6}\.(?:SH|SZ|BJ)", code)
            and publication == day.strftime("%Y%m%d")
            and 0 < len(name) <= 64
            and 0 < len(title) <= 500
            and 0 < len(org) <= 128
            and len(rating) <= 32
            and not any("\0" in (v or "") for v in values)
        ):
            skipped += 1
            continue
        # report_rc emits multiple forecasts per document, not multiple documents.
        key = (code, title)
        item = {
            "ts_code": code,
            "name": name,
            "publish_date": day,
            "title": title,
            "org_name": org,
            "rating": rating or None,
            "source": SOURCE,
        }
        if key in records and item != records[key]:
            ambiguous.add(key)
        records[key] = item
    usable = [item for key, item in records.items() if key not in ambiguous]
    return usable, {
        "raw": len(items),
        "documents": len(usable),
        "excluded": skipped,
        "ambiguous": len(ambiguous),
        "at_cap": len(items) == MAX_ROWS,
    }


def supplement(db: Session) -> dict:
    """Claim yesterday once, after the second release. Fail closed on Redis or upstream errors."""
    if os.getenv("SELLSIDE_TUSHARE_RC") != "authorized":
        return {"status": "disabled"}
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    if (now.hour, now.minute) < (9, 30):
        return {"status": "not_due"}
    day = now.date() - timedelta(days=1)
    result = {"date": day.isoformat(), "inserted": 0}
    try:
        token = get_settings().tushare_token
        if not token:
            return {**result, "status": "missing_configuration"}
        if not get_redis_client().set(f"sellside:report_rc:{day}", "1", nx=True, ex=172800):
            return {**result, "status": "already_attempted"}
        records, stats = normalize(_fetch(day, token), day)
        result.update(stats)
        if records:
            stmt = (
                insert(ResearchReport)
                .values(records)
                .on_conflict_do_nothing(index_elements=["ts_code", "title", "publish_date"])
            )
            result["inserted"] = len(db.execute(stmt.returning(ResearchReport.id)).all())
            result["existing_keys"] = len(records) - result["inserted"]
            db.commit()
        result["status"] = (
            "partial" if any(stats[k] for k in ("ambiguous", "excluded", "at_cap")) else "success"
        )
    except Exception as exc:
        db.rollback()
        result.update(status="failed", inserted=0, error_type=type(exc).__name__)
    return result
