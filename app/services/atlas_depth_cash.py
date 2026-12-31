"""Strict two-period CNY cash-flow checks for pinned originals. No OCR or inference."""

import json
import re
from decimal import Decimal

from redis.exceptions import RedisError

from app.config import get_settings
from app.core.redis_client import get_cache_redis_client

# A separate methodology version invalidates both work receipts and derived cells.
PREFIX = "atlas:cash:v1:"
EXTRA_ANNUAL = {
    "600026.SH": {
        "name": "中远海能",
        "year": 2025,
        "date": "2026-03-27",
        "announcement": "1225038087",
        "sha256": "2408a9cb3d461e4e7c2400447a93c3fc17f9c99df878df25fee991e8f4446254",
    },
}
_LABELS = ("经营活动现金流入小计", "经营活动现金流出小计", "经营活动产生的现金流量净额")
_AMOUNT = r"-?[1-9][0-9]{0,2}(?:,[0-9]{3}){1,5}\.[0-9]{2}"


def key(sample):
    return PREFIX + sample["announcement"] + ":" + sample["sha256"]


def _pair(values):
    if (
        not isinstance(values, list)
        or len(values) != 2
        or not all(isinstance(v, str) and re.fullmatch(_AMOUNT, v) for v in values)
    ):
        raise ValueError("numeric_format")
    return [Decimal(v.replace(",", "")) for v in values]


def reconcile(cells):
    incoming, paid, net = [_pair(cells[k]) for k in ("incoming", "paid", "net")]
    if min(*incoming, *paid) < 0 or any(incoming[i] - paid[i] != net[i] for i in (0, 1)):
        raise ValueError("cash_identity")
    return net


def cash(pages, year, period):
    """One unambiguous header; at most one continuation with complete two-column rows."""
    clean = ["".join(p.split()) for p in pages]
    title = "合并现金流量表"
    headers = [i for i, p in enumerate(clean) if title in p and "经营活动产生的现金流量" in p]
    if len(headers) != 1 or clean[headers[0]].count(title) != 1:
        raise ValueError("header")
    start = headers[0]
    first = clean[start].split(title)[1]
    month, suffix = ("12", "年度") if period == "annual" else ("6", "年半年度")
    scope = (
        rf"{year}年1[—–\-]{month}月单位[：:]元币种[：:]人民币项目附注"
        rf"{year}{suffix}{year-1}{suffix}一、经营活动产生的现金流量[：:]"
    )
    if not re.match(scope, first):
        raise ValueError("scope_unit_or_period")
    body = re.split(
        r"母公司|合并(?:利润表|资产负债表|现金流量表)|二、投资活动",
        first + "".join(clean[start + 1 : start + 2]),
        maxsplit=1,
    )[0]
    cells = {"header": start + 1}
    offset = 0
    for field, label in zip(("incoming", "paid", "net"), _LABELS, strict=True):
        match = re.search(label + rf"({_AMOUNT})({_AMOUNT})(?![0-9.,])", body)
        if body.count(label) != 1 or not match or match.start() < offset:
            raise ValueError("ambiguous_" + field)
        if match.start() < len(first) < match.end():
            raise ValueError("split_row")
        cells[field] = list(match.groups())
        offset = match.end()
    cells["end"] = start + 1 + int(offset > len(first))
    reconcile(cells)
    return cells


def entry(sample, url, code, report_id):
    """Called only after rechecking the live catalogue and PDF hash. Never render cache prose."""
    if not get_settings().cache_redis_url.strip():
        return None
    try:
        raw = get_cache_redis_client().get(key(sample))
        if not raw or len(raw) > 16384:
            return None
        record = json.loads(raw)
        if (
            record["status"] != "checked"
            or record["code"] != code
            or record["report_id"] != report_id
            or record["versions"] != [report_id]
            or record["issues"] != []
            or record["repaired"] is not False
            or record["unreadable"] != []
            or record["no_text"] != []
            or record["original"] != sample["sha256"]
            or record["announcement"] != sample["announcement"]
            or record["date"] != sample["date"]
            or record["year"] != sample["year"]
            or record["period"] != "annual"
        ):
            return None
        cells = record["cells"]
        first, last = cells["header"], cells["end"]
        if not all(type(n) is int for n in (first, last, record["pages"])) or not (
            1 <= first <= last <= record["pages"] <= 600 and last - first <= 1
        ):
            return None
        if record["cash_pages"] != [first, last]:
            return None
        current, prior = reconcile(cells)
    except (RedisError, KeyError, TypeError, ValueError):
        return None
    year = sample["year"]
    where = str(first) if first == last else f"{first}–{last}"
    return {
        "title": f"{year} 年经营活动现金流量净额 {current:,.2f} 元",
        "detail": (
            f"合并口径，经营活动现金流入 {cells['incoming'][0]} 元，流出 {cells['paid'][0]} 元。"
            f"{year-1} 年比较列净额 {prior:,.2f} 元。"
        ),
        "limit": "程序按原件文字层复算两期收支，未作版面核验。净额变化还需拆分回款和付现。",
        "label": f"巨潮资讯 · {year} 年报 · 人民币 · PDF 第 {where} 页",
        "date": sample["date"],
        "url": f"{url}#page={first}",
        "basis": "verified",
    }
