"""Snapshot-only business descriptions. The interactive path has no provider side effects."""

import json
import re
import time
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from redis.exceptions import RedisError
from sqlalchemy import select

from app.config import get_settings
from app.core.redis_client import get_cache_redis_client
from app.models.etf import ETFInfo
from app.services.venues import STOCKS, names

CN = ZoneInfo("Asia/Shanghai")
US = json.loads(Path(__file__).with_name("atlas_us.json").read_text(encoding="utf8"))
EXCHANGES = {"SSE": ".SH", "SZSE": ".SZ"}
PREFIX = "atlas:cn:v1:"
MAX_AGE = 30
FIELDS = {
    "stock_basic": ("ts_code", "name", "exchange"),
    "stock_company": ("ts_code", "com_name", "exchange", "main_business"),
}


def eligible(code, market):
    if market == "A股":
        return bool(re.fullmatch(r"[0-9]{6}\.(SH|SZ)", code))
    return market == "US" and bool(re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}\.US", code))


def _fold(name):
    return "".join(name.split()).casefold()


def _text(value):
    if not isinstance(value, str):
        return None
    value = " ".join(value.split())
    if (
        not 4 <= len(value) <= 3000
        or re.search(r"https?://|www\.|[<>@\x00-\x1f]|待更新|暂无数据|未披露|暂无资料", value, re.I)
        or not re.search("[一-龥a-zA-Z]", value)
    ):
        return None
    return value


def _fetch(api, exchange, token):
    with httpx.Client(timeout=16, follow_redirects=False, trust_env=False) as client:
        res = client.post(
            "https://api.tushare.pro/",
            json={
                "api_name": api,
                "token": token,
                "fields": ",".join(FIELDS[api]),
                "params": {
                    "exchange": exchange,
                    **({"list_status": "L"} if api == "stock_basic" else {}),
                },
            },
        )
        res.raise_for_status()
        body = res.json()
    if not isinstance(body, dict) or body.get("code") != 0:
        raise ValueError("supplier_unavailable")
    return body.get("data")


def records(data, api, exchange):
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("fields"), list)
        or not isinstance(data.get("items"), list)
    ):
        raise ValueError("shape")
    fields = data["fields"]
    rows = data["items"]
    if (
        sorted(fields) != sorted(FIELDS[api])
        or not rows
        or len(rows) >= (4500 if api == "stock_company" else 6000)
    ):
        raise ValueError("truncated_or_schema")
    out = {}
    for r in rows:
        if not isinstance(r, list) or len(r) != len(fields):
            raise ValueError("row_shape")
        row = dict(zip(fields, r, strict=True))
        code = row["ts_code"]
        if (
            not isinstance(code, str)
            or not eligible(code, "A股")
            or not code.endswith(EXCHANGES[exchange])
            or row["exchange"] != exchange
        ):
            continue
        out[code] = None if code in out else row
    return out


def normalize(listed, companies, inventory, day):
    """Reject duplicate codes on either side. Never attach the previous holder's profile."""
    encoded = {}
    for code, name in inventory.items():
        item, listing = companies.get(code), listed.get(code)
        if (
            not item
            or not listing
            or not isinstance(listing["name"], str)
            or _fold(listing["name"]) != _fold(name)
        ):
            continue
        value = _text(item["main_business"])
        if not value or not _text(item["com_name"]):
            continue
        encoded[code] = json.dumps([name, day.isoformat(), value], ensure_ascii=False)
    return encoded


def publish(cache, exchange, encoded, expected):
    # Keep the last good complete hash during upstream failures. A temporary key
    # expires automatically even if the connection drops before RENAME.
    from uuid import uuid4

    key = PREFIX + exchange
    if expected < 1 or len(encoded) < 0.8 * expected or len(encoded) < cache.hlen(key) * 0.95:
        raise ValueError("snapshot_too_small")
    stage = key + ":stage:" + uuid4().hex
    with cache.pipeline(transaction=True) as pipe:
        pipe.hset(stage, mapping=encoded)
        pipe.expire(stage, 300)
        written, expiry = pipe.execute()
    if not expiry or written != len(encoded) or cache.hlen(stage) != written:
        raise ValueError("incomplete_stage")
    if not cache.expire(stage, MAX_AGE * 86400):
        raise ValueError("expired_stage")
    cache.rename(stage, key)
    return written


def refresh():
    from app.core.database import SessionLocal

    token = get_settings().tushare_token
    if not token or not get_settings().cache_redis_url.strip():
        return {"skipped": True, "skip_reason": "provider_or_dedicated_cache_missing"}
    with SessionLocal() as db:
        inventory = dict(
            db.execute(
                select(ETFInfo.code, ETFInfo.name).where(
                    ETFInfo.market == "A股",
                    ETFInfo.instrument_type == "STOCK",
                    ETFInfo.status == "active",
                )
            ).all()
        )
    cache = get_cache_redis_client()
    summary = {}
    failed = []
    for exchange, suffix in EXCHANGES.items():
        members = {c: n for c, n in inventory.items() if c.endswith(suffix) and eligible(c, "A股")}
        stats = summary[exchange] = {"in_scope": len(members), "written": 0}
        try:
            batches = {}
            for api in FIELDS:
                time.sleep(1)
                batches[api] = records(_fetch(api, exchange, token), api, exchange)
            values = normalize(
                batches["stock_basic"], batches["stock_company"], members, datetime.now(CN).date()
            )
            stats["accepted"] = len(values)
            stats["written"] = publish(cache, exchange, values, len(members))
        except (httpx.HTTPError, ValueError, TypeError, RedisError) as exc:
            # No raw upstream messages in logs. Stop on transport, throttle or quota.
            stats["reason"] = type(exc).__name__
            failed.append(exchange)
            if isinstance(exc, httpx.HTTPStatusError):
                stats["status"] = exc.response.status_code
            if not (isinstance(exc, ValueError) and str(exc) == "snapshot_too_small"):
                break
            stats["reason"] = "snapshot_too_small"
    count = sum(s["written"] for s in summary.values())
    return {"per_source": summary, "written": count, "failed": failed if count else ["__job__"]}


def cn_entry(code, name, raw, day):
    if not raw:
        return None
    try:
        stored, stamp, value = json.loads(raw)
        age = (day - date.fromisoformat(stamp)).days
    except (TypeError, ValueError):
        return None
    if stored != name or not 0 <= age < MAX_AGE or not _text(value):
        return None
    return {"text": value, "label": "Tushare · 主要业务及产品 · 采集日", "date": stamp, "url": None}


def us_entry(code, name):
    item = US["items"].get(code)
    if not item or code not in STOCKS or name not in names(code) or item["name"] != STOCKS[code][1]:
        return None
    parts = [item["description"].rstrip(".。")]
    if item["fields"]:
        parts.append("涉及领域 " + "、".join(item["fields"]))
    if item["products"]:
        parts.append("产品或服务线索（含历史） " + "、".join(item["products"]))
    return {
        "text": "。".join(parts) + "。",
        "date": US["as_of"],
        "label": "Wikidata · 公开条目快照",
        "url": "https://www.wikidata.org/wiki/" + item["id"],
    }


def profile(code, name):
    if code.endswith(".US"):
        return us_entry(code, name)
    if not get_settings().cache_redis_url.strip():
        return None
    try:
        key = PREFIX + ("SSE" if code.endswith(".SH") else "SZSE")
        raw = get_cache_redis_client().hget(key, code)
    except RedisError:
        return None
    return cn_entry(code, name, raw, datetime.now(CN).date())
