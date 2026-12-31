"""Read one bounded A-share archive slice. No retries or database side effects."""

import json
import math
import re
import time
from datetime import date
from email.utils import parsedate_to_datetime
from threading import Lock

import requests

from app.config import get_settings

_URL = "https://api.tushare.pro"
_EXCHANGE = {"SH": "SSE", "SZ": "SZSE", "BJ": "BSE"}
_FIELDS = {
    "stock_basic": "ts_code,name,exchange,list_date,list_status,delist_date",
    "trade_cal": "exchange,cal_date,is_open",
    "daily": "ts_code,trade_date,open,high,low,close,pre_close,pct_chg,vol,amount",
    "adj_factor": "ts_code,trade_date,adj_factor",
    "suspend_d": "ts_code,trade_date,suspend_timing,suspend_type",
    "daily_basic": (
        "ts_code,trade_date,close,turnover_rate,turnover_rate_f,pe,pe_ttm,pb,"
        "total_share,float_share,free_share,total_mv,volume_ratio,circ_mv"
    ),
}
# The ECS runner owns the distributed lease. Pace even consecutive slices in one process.
_lock = Lock()
_next_request = 0.0


class ArchiveSourceError(ValueError):
    """Only locally defined labels and integer status codes may reach the job log."""

    def __init__(self, reason: str, cooldown: int = 0):
        super().__init__(reason)
        self.reason = reason
        self.cooldown = cooldown


def _retry_after(value: str | None) -> int:
    if not value:
        return 0
    value = value.strip()
    if re.fullmatch(r"[0-9]{1,10}", value):
        return int(value)
    try:
        until = parsedate_to_datetime(value)
        if until.tzinfo is not None:
            return max(0, math.ceil(until.timestamp() - time.time()))
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    return 0


def _failure(api: str, status: int, wait: int, message: str = "", *, http=False):
    # Some provider failures use the same numeric code for quota and authorization.
    if status == 429 or re.search(
        r"频率|频次|限流|每分钟|每小时|每天最多|每日至多|访问次数|rate.limit|too many requests",
        message,
        re.I,
    ):
        seconds = 86400 if re.search("每天|每日|当天|今日", message) else 300
        if "每小时" in message:
            seconds = max(seconds, 3600)
        return ArchiveSourceError(f"rate:{api}:{status}", max(wait, seconds))
    if status in (401, 403, 2002) or re.search(r"权限|积分不足|token|无权", message, re.I):
        return ArchiveSourceError(f"permission:{api}:{status}", wait)
    return ArchiveSourceError(f"{'http' if http else 'provider'}:{api}:{status}", wait)


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _finite(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError
    return number


def _rows(api: str, response: requests.Response, *, fields_by_api=None, cap=5000) -> list[dict]:
    wait = _retry_after(response.headers.get("Retry-After"))
    if response.status_code != 200:
        raise _failure(api, response.status_code, wait, http=True)
    invalid = ArchiveSourceError(f"malformed:{api}", wait)
    try:
        payload = json.loads(
            response.content.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_finite,
            parse_float=_finite,
        )
    except (ValueError, RecursionError):
        raise invalid from None
    if not isinstance(payload, dict) or type(payload.get("code")) is not int:
        raise invalid
    if payload["code"]:
        msg = payload.get("msg")
        raise _failure(api, payload["code"], wait, msg if isinstance(msg, str) else "")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise invalid
    for section in (payload, data):
        if section.get("has_more", False) not in (False, 0):
            raise ArchiveSourceError(f"capped:{api}", wait)
    fields, items = data.get("fields"), data.get("items")
    expected = (fields_by_api or _FIELDS)[api].split(",")
    if (
        not isinstance(items, list)
        or not isinstance(fields, list)
        or not all(isinstance(x, str) for x in fields)
        or sorted(fields) != sorted(expected)
    ):
        raise invalid
    # One security and at most 4000 calendar days. Reject even a silently full page.
    if len(items) >= cap:
        raise ArchiveSourceError(f"capped:{api}", wait)
    result = []
    for row in items:
        if not isinstance(row, list) or len(row) != len(fields):
            raise invalid
        if any(v is not None and type(v) not in (str, int, float) for v in row):
            raise invalid
        result.append(dict(zip(fields, row, strict=True)))
    return result


def _post(
    session: requests.Session, api: str, params: dict, token: str, *, fields_by_api=None, cap=5000
) -> list[dict]:
    global _next_request
    with _lock:
        delay = _next_request - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        try:
            response = session.post(
                _URL,
                json={
                    "api_name": api,
                    "params": params,
                    "fields": (fields_by_api or _FIELDS)[api],
                    "token": token,
                },
                allow_redirects=False,
                verify=True,
                timeout=(5, 30),
            )
        except requests.Timeout:
            raise ArchiveSourceError(f"timeout:{api}", 60) from None
        except requests.RequestException:
            raise ArchiveSourceError(f"transport:{api}", 60) from None
        finally:
            _next_request = time.monotonic() + 2
        return _rows(api, response, fields_by_api=fields_by_api, cap=cap)


def fetch(code: str, start: date, end: date) -> dict[str, list[dict]]:
    """Fetch raw row dictionaries. Identity, trading days and joins are verified separately."""
    if (
        not isinstance(code, str)
        or not re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)", code)
        or type(start) is not date
        or type(end) is not date
        or not 0 <= (end - start).days < 4000
        or start.year > 9989
    ):
        raise ArchiveSourceError("invalid_scope")
    try:
        anniversary = start.replace(year=start.year + 10)
    except ValueError:  # February 29
        anniversary = start.replace(year=start.year + 10, day=28)
    if (end - anniversary).days > 30:
        raise ArchiveSourceError("invalid_scope")

    token = get_settings().tushare_token.strip()
    if not token:
        raise ArchiveSourceError("permission:stock_basic:missing_token")
    window = {"start_date": start.strftime("%Y%m%d"), "end_date": end.strftime("%Y%m%d")}
    result = {}
    with requests.Session() as session:
        session.trust_env = False
        for api in _FIELDS:
            if api == "stock_basic":
                params = {"ts_code": code}
            elif api == "trade_cal":
                params = {"exchange": _EXCHANGE[code[-2:]], **window}
            else:
                params = {"ts_code": code, **window}
            result[api] = _post(session, api, params, token)
    return result
