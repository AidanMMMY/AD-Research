"""交易所官方披露页 → PDF 直链解析。

支持 SSE / SZSE / BSE。统一接口：给定 ts_code + 日期范围，
返回可能的 PDF URL 列表（按时间倒序）。

实现说明：
- SSE 的 listing API ``queryCompanyBulletinNew.do`` 返回 JSON，
  PDF 链接在 ``URL`` 字段（相对路径如 ``/disclosure/listedinfo/
  announcement/c/new/2026-06-22/600519_20260622_ZTRO.pdf``）。
- SZSE 的 listing API ``/api/disc/announcement/annList`` 返回
  JSON，PDF 链接在 ``attachPath`` 字段（相对路径）。
- BSE 的 API 在我们这边被 WAF 阻断 — 本版本对 BSE 返回 None。

PDF 实际下载：
- SZSE 直接从 ``disc.static.szse.cn`` 拿 PDF，无需 JS；
- SSE 的 ``static.sse.com.cn`` 有 ``acw_sc__v2`` 反爬挑战，
  无浏览器自动化时只能拿到 JS 质询页（HTML）。我们把质询
  视为 fail，并记录日志，不执行质询脚本。
"""

from __future__ import annotations

import logging
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import requests

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Public constants — also re-used by ``CninfoReportService`` for the
# Provider builder to construct files / labels etc.
# ---------------------------------------------------------------------------


_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


# Endpoints
_SSE_LIST_URL = "https://query.sse.com.cn/security/stock/queryCompanyBulletinNew.do"
_SSE_STATIC_BASE = "https://static.sse.com.cn"

_SZSE_LIST_URL = "https://www.szse.cn/api/disc/announcement/annList"
_SZSE_STATIC_BASE = "https://disc.static.szse.cn"

# BSE's CDN appears to block our network tier (302 challenge). Left
# as a stub so callers know the provider exists for BSE even when
# we cannot currently resolve any URL.
_BSE_LIST_URL = "https://www.bse.cn/notice/announcement.html"


# Network params
_REQUEST_TIMEOUT = 15


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


_MAX_PDF_BYTES = 16 * 1024 * 1024
_SSE_PDF = re.compile(
    r"https://static\.sse\.com\.cn/disclosure/listedinfo/announcement/c/new/"
    r"([0-9]{4}-[0-9]{2}-[0-9]{2})/([0-9]{6})_([0-9]{8})_[a-zA-Z0-9_-]{1,64}\.(?:pdf|PDF)"
)
_SZSE_PDF = re.compile(
    r"https://disc\.static\.szse\.cn/(?:download/)?disc/disk[0-9]{2}/finalpage/"
    r"([0-9]{4}-[0-9]{2}-[0-9]{2})/[a-zA-Z0-9_-]{1,64}\.(?:pdf|PDF)"
)


def exchange_pdf_url(path: str) -> str | None:
    """Only direct, dated HTTPS disclosure paths. No queries or redirects."""
    match = _SSE_PDF.fullmatch(path) or _SZSE_PDF.fullmatch(path)
    if not match:
        return None
    try:
        date.fromisoformat(match[1])
    except ValueError:
        return None
    if match.re is _SSE_PDF and match[1].replace("-", "") != match[3]:
        return None
    return path


def exchange_pdf_date(url: str, ts_code: str) -> date:
    """Verify the code and exchange before trusting the date in a PDF path."""
    if exchange_pdf_url(url):
        sse = _SSE_PDF.fullmatch(url)
        if sse and ts_code == f"{sse[2]}.SH":
            return date.fromisoformat(sse[1])
        szse = _SZSE_PDF.fullmatch(url)
        if szse and ts_code.endswith(".SZ"):
            return date.fromisoformat(szse[1])
    raise ValueError("无效的交易所 PDF 链接或与标的代码不匹配")


def _exchange_for_code(stock_code: str) -> str | None:
    """Return ``"SSE"`` / ``"SZSE"`` / ``"BSE"`` for a 6-digit A-share code.

    Mirrors the logic in ``app.data.disclosure_routes._exchange_for`` so
    the provider and the seeder agree on the routing rule.
    """
    code = stock_code
    if len(code) > 6:
        code = code[:6]
    if not code:
        return None
    if code.startswith(("60", "68")):
        return "SSE"
    if code.startswith(("00", "30")):
        return "SZSE"
    if code.startswith(("83", "87", "88", "92", "43", "4")):
        return "BSE"
    return None


def _strip_ts_suffix(ts_code: str) -> str:
    """``600519.SH`` → ``600519``."""
    return ts_code.split(".")[0] if ts_code else ""


def _levenshtein(a: str, b: str) -> int:
    """Compact Levenshtein distance for short hint matches.

    Standard DP, bounded on the smaller string length so we don't
    blow up on long titles.  Not optimised — used for ranking at
    most ~50 candidates per call.
    """
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    if len(a) > len(b):
        a, b = b, a
    n, m = len(a), len(b)
    prev = list(range(n + 1))
    for j in range(1, m + 1):
        cur = [j] + [0] * n
        for i in range(1, n + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            cur[i] = min(cur[i - 1] + 1, prev[i] + 1, prev[i - 1] + cost)
        prev = cur
    return prev[n]


def _score(title: str, hint: str | None) -> int:
    """Return the title similarity score."""
    base = 0
    if hint:
        # Match against the first 30 chars of the title which carry
        # the report name (e.g. "贵州茅台2025年年度报告").
        head = re.sub(r"\s+", "", title[:30])
        ref = re.sub(r"\s+", "", hint[:30])
        if head and head == ref:
            base += 100
        else:
            d = _levenshtein(head, ref)
            base += max(0, 30 - d)
    return base


# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------


class ExchangeProvider:
    """给定 ``ts_code`` + 日期范围，从 SSE / SZSE / BSE 列表页找出
    可能的 PDF 链接（按时间倒序）。"""

    name = "exchange"

    def __init__(self, session: requests.Session | None = None) -> None:
        self.session = session or requests.Session()
        self.session.headers.update(_HEADERS)
        self._next_request = 0.0

    def _pace(self):
        # Single-user CLI, sequential requests only. Do not retry blocked requests.
        delay = self._next_request - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        self._next_request = time.monotonic() + 1.0

    # ----- public API ------------------------------------------------

    def find_report_pdf(
        self,
        ts_code: str,
        target_date: date,
        title_hint: str | None = None,
        *,
        tolerance_days: int = 7,
    ) -> str | None:
        """Return a candidate PDF URL or ``None`` if nothing found.

        Tries the exchange that owns ``ts_code`` first; if no candidate
        matches the date + title hint, walks a wider date window
        (``tolerance_days`` each side) so we don't miss reports that
        were published a day or two before/after ``target_date`` due
        to timezone drift.

        Returns the first (best-scored) URL.  The caller is expected
        to ``requests.get()`` it with the same session and inspect the
        ``Content-Type`` header — many exchanges return ``text/html``
        with a JS challenge instead of the actual PDF.
        """
        code = _strip_ts_suffix(ts_code)
        if not code:
            return None
        exchange = _exchange_for_code(code)
        if exchange is None:
            logger.info("ExchangeProvider: unknown exchange for %s", ts_code)
            return None

        earliest = target_date - timedelta(days=tolerance_days)
        latest = target_date + timedelta(days=tolerance_days)

        try:
            rows = self.announcements(ts_code, earliest, latest)
        except (requests.RequestException, ValueError) as exc:
            logger.warning("ExchangeProvider.%s: %s", exchange, exc)
            return None

        if not rows:
            return None

        if title_hint and tolerance_days == 0:
            # Never attach a merely similar PDF to an existing announcement.
            normalized = re.sub(r"\s|<[^>]*>", "", title_hint)
            matches = set()
            for row in rows:
                if (
                    row["date"] != target_date
                    or re.sub(r"\s|<[^>]*>", "", row["title"]) != normalized
                ):
                    continue
                if exchange_pdf_date(row["url"], ts_code) == target_date:
                    matches.add(row["url"])
            return next(iter(matches)) if len(matches) == 1 else None

        scored: list[tuple[tuple[int, int], str]] = []
        for row in rows:
            url = row.get("url") or ""
            if not url:
                continue
            t = row.get("date") or target_date
            if isinstance(t, datetime):
                t = t.date()
            if not isinstance(t, date):
                t = target_date
            date_penalty = abs((t - target_date).days)  # 0..tolerance
            ttl_score = _score(row.get("title", ""), title_hint)
            # Combined score: higher is better.  ``ttl_score`` dominates;
            # ``date_penalty`` is the tiebreaker.
            combined = (-ttl_score, date_penalty)
            scored.append((combined, url))

        if not scored:
            return None
        scored.sort(key=lambda x: x[0])
        return scored[0][1]

    def download_pdf_bytes(self, url: str, timeout: int = 30) -> bytes:
        if not exchange_pdf_url(url):
            raise ValueError("非交易所 PDF 链接")
        self._pace()
        with self.session.get(url, timeout=timeout, stream=True, allow_redirects=False) as resp:
            if resp.status_code != 200:
                raise ValueError(f"PDF HTTP {resp.status_code}")
            if int(resp.headers.get("Content-Length", 0)) > _MAX_PDF_BYTES:
                raise ValueError("PDF 超过大小上限")
            data = bytearray()
            for block in resp.iter_content(chunk_size=65536):
                data.extend(block)
                if len(data) > _MAX_PDF_BYTES:
                    raise ValueError("PDF 超过大小上限")
                if len(data) >= 5 and not data.startswith(b"%PDF-"):
                    raise ValueError("返回内容不是 PDF")
            if not data.startswith(b"%PDF-") or b"%%EOF" not in data[-1024:]:
                raise ValueError("PDF 为空或不完整")
            return bytes(data)

    def download_candidate(
        self,
        url: str,
        target: str,
        timeout: int = 60,
    ) -> tuple[bool, str | None, int | None]:
        try:
            content = self.download_pdf_bytes(url, timeout)
            Path(target).write_bytes(content)
        except (requests.RequestException, OSError, ValueError) as exc:
            return False, str(exc), None
        return True, None, len(content)

    def announcements(self, ts_code: str, earliest: date, latest: date) -> list[dict[str, Any]]:
        """Fetch one page. Raise on bad responses, distinguish an empty page."""
        code = _strip_ts_suffix(ts_code)
        exchange = _exchange_for_code(code)
        if exchange == "BSE":
            return self._fetch_bse(code, earliest, latest)
        self._pace()
        if exchange == "SSE":
            resp = self.session.get(
                _SSE_LIST_URL,
                params={
                    "isPagination": "true",
                    "pageHelp.pageSize": "25",
                    "pageHelp.beginPage": "1",
                    "pageHelp.cacheSize": "1",
                    "pageHelp.endPage": "1",
                    "pageHelp.pageNo": "1",
                    "START_DATE": earliest.isoformat(),
                    "END_DATE": latest.isoformat(),
                    "SECURITY_CODE": code,
                },
                headers={"Referer": "https://www.sse.com.cn/disclosure/listedinfo/announcement/"},
                timeout=_REQUEST_TIMEOUT,
                allow_redirects=False,
            )
        elif exchange == "SZSE":
            resp = self.session.post(
                _SZSE_LIST_URL,
                json={
                    "seDate": [earliest.isoformat(), latest.isoformat()],
                    "stock": [code],
                    "channelCode": ["listedNotice_disc"],
                    "pageSize": 30,
                    "pageNum": 1,
                },
                headers={"Referer": "https://www.szse.cn/disclosure/listed/notice/index.html"},
                timeout=_REQUEST_TIMEOUT,
                allow_redirects=False,
            )
        else:
            raise ValueError("不支持的交易所")
        if resp.status_code != 200:
            raise ValueError(f"{exchange} HTTP {resp.status_code}")
        data = resp.json()
        if not isinstance(data, dict):
            raise ValueError(f"{exchange} 目录响应异常")
        page = data.get("pageHelp") or data
        items = page.get("data") if isinstance(page, dict) else None
        if not isinstance(items, list):
            raise ValueError(f"{exchange} 缺少公告列表")
        rows = []
        for item in items:
            if isinstance(item, list) and item:
                item = item[0]
            if not isinstance(item, dict):
                raise ValueError(f"{exchange} 公告格式异常")
            if exchange == "SSE":
                security = item.get("SECURITY_CODE")
                path = item.get("URL") or item.get("url")
                base = _SSE_STATIC_BASE
                published = _parse_sse_date(item.get("SSEDATE"))
            else:
                security = item.get("secCode") or item.get("stockCode")
                path = item.get("attachPath")
                base = _SZSE_STATIC_BASE
                published = _parse_szse_date(item.get("publishTime"))
            if isinstance(security, list):
                security = security[0] if security else None
            if security != code or not isinstance(path, str) or not published:
                continue
            url = path if path.startswith("https://") else base + "/" + path.lstrip("/")
            title = item.get("TITLE") or item.get("title")
            if not isinstance(title, str) or not url.startswith(base + "/"):
                continue
            if earliest <= published <= latest and exchange_pdf_url(url):
                rows.append(
                    {
                        "title": title,
                        "url": url,
                        "date": published,
                        "raw": item,
                    }
                )
        return rows

    def _fetch_bse(
        self,
        code: str,
        earliest: date,
        latest: date,
    ) -> list[dict[str, Any]]:
        """BSE listing endpoint.

        BSE's CDN appears to return a 302 challenge to unauthenticated
        clients, so we return an empty list without attempting a request.
        """
        logger.info("ExchangeProvider.BSE: no BSE coverage for %s", code)
        return []


# ---------------------------------------------------------------------------
# date helpers
# ---------------------------------------------------------------------------


def _parse_sse_date(raw: Any) -> date | None:
    """``2026-06-22`` or ``2026-06-22 09:00:00`` → date."""
    if not raw:
        return None
    s = str(raw).strip().split(" ")[0]
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def _parse_szse_date(raw: Any) -> date | None:
    """``2026-06-26 00:00:00`` → date."""
    if not raw:
        return None
    s = str(raw).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


__all__ = ["ExchangeProvider", "_exchange_for_code", "exchange_pdf_url", "exchange_pdf_date"]
