"""Dated Chinese observations. Period ends are labels, never release timestamps."""

from __future__ import annotations

import calendar
import math
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import requests

from app.data.providers.fund_flow_provider import _RateLimiter

# The same public tables used by AkShare, selecting by field name (not response order).
_TABLES = {
    "GDP": {"SUM_SAME": ("gdp_ytd_yoy", "GDP 年内累计同比", "%")},
    "CPI": {
        "NATIONAL_SAME": ("cpi_yoy", "全国 CPI 同比", "%"),
        "NATIONAL_SEQUENTIAL": ("cpi_mom", "全国 CPI 月环比", "%"),
    },
    "CURRENCY_SUPPLY": {"BASIC_CURRENCY_SAME": ("m2_yoy", "M2 同比", "%")},
    "PMI": {"MAKE_INDEX": ("pmi_manufacturing", "制造业 PMI", "点")},
}
_TENORS = {
    "on": "隔夜",
    "1w": "1周",
    "2w": "2周",
    "1m": "1月",
    "3m": "3月",
    "6m": "6月",
    "9m": "9月",
    "1y": "1年",
}
_limiter = _RateLimiter(0.5)


def _today() -> date:
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


def _number(raw):
    if isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _period(row: dict, quarterly: bool) -> date | None:
    try:
        d = datetime.strptime(row["REPORT_DATE"], "%Y-%m-%d %H:%M:%S").date()
    except (KeyError, TypeError, ValueError):
        return None
    if quarterly:
        if d.month % 3:
            return None
        label = "1" if d.month == 3 else f"1-{d.month // 3}"
        if row.get("TIME") != f"{d.year}年第{label}季度":
            return None
    elif row.get("TIME") not in {f"{d.year}年{d.month}月份", f"{d.year}年{d.month:02}月份"}:
        return None
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def _unique(observations: list[dict]) -> list[dict]:
    by_key = {}
    for row in observations:
        key = row["code"], row["period"]
        if key in by_key and by_key[key] != row:
            raise ValueError("Conflicting observations for one period")
        by_key[key] = row
    return list(by_key.values())


def eastmoney(table: str) -> list[dict]:
    fields = _TABLES[table]
    _limiter.acquire()
    response = requests.get(
        "https://datacenter-web.eastmoney.com/api/data/v1/get",
        params={
            "reportName": f"RPT_ECONOMY_{table}",
            "columns": ",".join(("REPORT_DATE", "TIME", *fields)),
            "pageNumber": 1,
            "pageSize": 36,
            "sortColumns": "REPORT_DATE",
            "sortTypes": -1,
            "source": "WEB",
            "client": "WEB",
        },
        timeout=(4, 12),
    )
    response.raise_for_status()
    observations = []
    today = _today()
    for row in response.json()["result"]["data"]:
        period = _period(row, table == "GDP")
        if not period or period > today:
            continue
        for field, (code, name, unit) in fields.items():
            value = _number(row.get(field))
            if value is None or (table == "PMI" and not 0 < value <= 100):
                continue
            observations.append(
                {"code": code, "name_zh": name, "unit": unit, "value": value, "period": period}
            )
    return _unique(observations)


def shibor(*, pro=None) -> list[dict]:
    """All eight tenors in one bounded request, rates in percent (Tushare doc 149)."""
    if pro is None:
        import tushare as ts

        from app.config import get_settings

        token = get_settings().tushare_token
        if not token:
            return []
        pro = ts.pro_api(token, timeout=15)
    today = _today()
    start = today - timedelta(days=60)
    frame = pro.shibor(start_date=f"{start:%Y%m%d}", end_date=f"{today:%Y%m%d}")
    observations = []
    for row in frame.to_dict("records"):
        try:
            raw = row["date"]
            if not isinstance(raw, str) or len(raw) != 8:
                continue
            day = datetime.strptime(raw, "%Y%m%d").date()
        except (KeyError, ValueError):
            continue
        if not start <= day <= today:
            continue
        for field, label in _TENORS.items():
            value = _number(row.get(field))
            if value is not None and value > 0:
                observations.append(
                    {
                        "code": f"shibor_{field}",
                        "name_zh": f"SHIBOR {label}",
                        "unit": "%",
                        "value": value,
                        "period": day,
                    }
                )
    return _unique(observations)


# Curated statistical release. A subsequent quarter must be independently
# verified before changing this URL, the table checks and the vintage marker.
GDP_VINTAGE = date(2026, 9, 30)
GDP_RELEASE = "https://www.stats.gov.cn/sj/zxfb/202610/t20261020_1965658.html"


def nbs_quarterly_gdp() -> list[dict]:
    """Extract the year-on-year table, not the adjacent seasonally adjusted QoQ table."""
    from bs4 import BeautifulSoup

    response = requests.get(GDP_RELEASE, timeout=(4, 12))
    response.raise_for_status()
    soup = BeautifulSoup(response.content, "html.parser", from_encoding="utf-8")
    if not soup.title or "2026年三季度国内生产总值初步核算结果" not in soup.title.get_text():
        raise ValueError("Unexpected GDP release title")
    observations = []
    headline = set()
    for table in soup.find_all("table"):
        rows = [
            [cell.get_text("", strip=True) for cell in tr.find_all(["td", "th"])]
            for tr in table.find_all("tr")
        ]
        if len(rows) < 4:
            continue
        if (
            rows[0] == ["", "绝对额（亿元）", "比上年同期增长（%）"]
            and rows[1] == ["三季度", "前三季度", "三季度", "前三季度"]
            and len(rows[2]) == 5
            and rows[2][0] == "GDP"
        ):
            headline.add(_number(rows[2][3]))
        if (
            rows[0] != ["单位：%"]
            or rows[1] != ["年份", "1季度", "2季度", "3季度", "4季度"]
            or rows[-1] != ["注：同比增长速度为与上年同期对比的增长速度。"]
        ):
            continue
        for row in rows[2:-1]:
            if len(row) != 5 or not row[0].isdigit():
                continue
            year = int(row[0])
            if not 2021 <= year <= GDP_VINTAGE.year:
                continue
            for q, raw in enumerate(row[1:], 1):
                period = date(year, 3 * q, calendar.monthrange(year, 3 * q)[1])
                value = _number(raw)
                if period <= GDP_VINTAGE and value is not None:
                    observations.append(
                        {
                            "code": "gdp_yoy",
                            "name_zh": "GDP 单季同比",
                            "unit": "%",
                            "value": value,
                            "period": period,
                        }
                    )
    observations = _unique(observations)
    current = [r["value"] for r in observations if r["period"] == GDP_VINTAGE]
    if len(current) != 1 or headline != set(current):
        raise ValueError("Quarterly GDP series disagrees with the release headline")
    return observations
