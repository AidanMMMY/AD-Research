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


# Layout exceptions apply only to these byte-identical annual filings.
_LAYOUTS = {
    ("1225065145", "16f95f70527db59dcf2736f276a9479cf7ee917e5f71e4f6cbbe83acbad9f4b6"): (
        "000333.SZ",
        137,
        1000,
        None,
    ),
    ("1225240660", "7a2e321f049401fd34dfbf8c22964e804d16f077ece9382791cb2b2ce0c74676"): (
        "000568.SZ",
        82,
        1,
        98,
    ),
}


def _layout(sample):
    return _LAYOUTS.get((sample["announcement"], sample["sha256"]))


def key(sample):
    prefix = "atlas:cash:v2:" if _layout(sample) else PREFIX
    return prefix + sample["announcement"] + ":" + sample["sha256"]


def _column_row(body, label, count, scale, note=""):
    if body.count(label) != 1:
        raise ValueError("cash_label")
    tail = body.split(label, 1)[1].lstrip()
    if note and not tail.startswith(note):
        raise ValueError("cash_note")
    fields = tail[len(note) :].split(maxsplit=count)
    if len(fields) != count + 1 or not re.match("[一-鿿]", fields[-1]):
        raise ValueError("cash_columns")
    pattern = r"[1-9][0-9]{0,2}(?:,[0-9]{3}){1,4}" if scale == 1000 else _AMOUNT
    amounts = []
    for token in fields[:-1]:
        negative = scale == 1000 and token.startswith("(") and token.endswith(")")
        value = token[1:-1] if negative else token
        if not re.fullmatch(pattern, value):
            raise ValueError("cash_token")
        amounts.append(Decimal(value.replace(",", "")) * (-scale if negative else scale))
    return amounts


def _pinned_cash(pages, sample, layout):
    code, page, scale, currency_page = layout
    if (
        sample["code"] != code
        or sample["year"] != 2025
        or sample["period"] != "annual"
        or len(pages) < (currency_page or page)
    ):
        raise ValueError("cash_edition")
    raw = pages[page - 1]
    flat = "".join(raw.split())
    if scale == 1000:
        header = (
            "2025年度合并及公司现金流量表(除特别注明外，金额单位为人民币千元)"
            "项目附注2025年度2024年度2025年度2024年度合并合并公司公司一、经营活动产生/(使用)的现金流量"
        )
        label, note, count = "经营活动产生/(使用)的现金流量净额", "四(64)(h)", 4
    else:
        header = "5、合并现金流量表单位：元项目2025年度2024年度一、经营活动产生的现金流量："
        label, note, count = _LABELS[2], "", 2
        if "4、记账本位币以人民币为记账本位币。" not in "".join(pages[currency_page - 1].split()):
            raise ValueError("cash_currency")
    if flat.count(header) != 1 or "二、投资活动" not in raw:
        raise ValueError("cash_layout")
    body = raw.split("二、投资活动", 1)[0] + "二、投资活动"
    labels = (*_LABELS[:2], label)
    if any(body.count(k) != 1 for k in labels) or not (
        flat.index(header) < flat.index(labels[0])
        and body.index(labels[0]) < body.index(labels[1]) < body.index(label)
    ):
        raise ValueError("cash_order")
    incoming, paid, net = [
        _column_row(body, k, count, scale, note if k == label else "") for k in labels
    ]
    # Verify the company columns too, but only expose the two consolidated columns.
    for i, p, n in zip(incoming, paid, net, strict=True):
        if i <= 0 or (p >= 0 if scale == 1000 else p <= 0) or i - abs(p) != n:
            raise ValueError("cash_identity")
    cells = {"header": page, "end": page}
    for k, row in (("incoming", incoming), ("paid", list(map(abs, paid))), ("net", net)):
        cells[k] = [f"{v:,.2f}" for v in row[:2]]
    reconcile(cells)
    return cells


def inspect_cash(pages, sample):
    if layout := _layout(sample):
        return _pinned_cash(pages, sample, layout)
    return cash(pages, sample["year"], sample["period"])


def evidence_pages(cells, sample):
    target = set(range(cells["header"], cells["end"] + 1))
    if (layout := _layout(sample)) and layout[3]:
        target.add(layout[3])
    return target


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
        # The compact representation locates the row, but cannot distinguish
        # a note number from the first digit of a value. Require two intact
        # amount tokens on the original page and an unambiguous end of row.
        page = pages[start + int(match.start() >= len(first))]
        spaced_label = r"\s*".join(label)
        columns = re.findall(
            spaced_label + rf"\s+({_AMOUNT})\s+({_AMOUNT})(?=\s*(?:[一-鿿]|\Z))", page
        )
        if columns != [match.groups()]:
            raise ValueError("cash_columns_" + field)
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
        provenance = ""
        if layout := _layout(sample):
            issuer, page, scale, currency_page = layout
            if (
                issuer != code
                or first != page
                or last != page
                or sample["year"] != 2025
                or record["pages"] < (currency_page or page)
            ):
                return None
            provenance = (
                "原表单位为人民币千元，取合并两列并换算为元。"
                if scale == 1000
                else f"原表单位为元，人民币口径见 PDF 第 {currency_page} 页。"
            )
        current, prior = reconcile(cells)
    except (RedisError, KeyError, TypeError, ValueError):
        return None
    year = sample["year"]
    where = str(first) if first == last else f"{first}–{last}"
    return {
        "title": f"{year} 年经营活动现金流量净额 {current:,.2f} 元",
        "detail": (
            f"合并口径，经营活动现金流入 {cells['incoming'][0]} 元，流出 {cells['paid'][0]} 元。"
            f"{year-1} 年比较列净额 {prior:,.2f} 元。{provenance}"
        ),
        "limit": "程序按原件文字层复算两期收支，未作版面核验。净额变化还需拆分回款和付现。",
        "label": f"巨潮资讯 · {year} 年报 · 人民币 · PDF 第 {where} 页",
        "date": sample["date"],
        "url": f"{url}#page={first}",
        "basis": "verified",
    }
