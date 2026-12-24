"""Legacy CNINFO feed. Production reads the shared report catalogue instead."""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC, datetime

import requests

from app.data.providers.disclosure_http import cninfo_request
from app.services.news.crawler.base import BaseCrawler, _Response
from app.services.news.crawler.types import RawArticle

logger = logging.getLogger(__name__)

CNINFO_QUERY_URL = "https://www.cninfo.com.cn/new/hisAnnouncement/query"
CNINFO_DETAIL_URL = "https://www.cninfo.com.cn/new/disclosure/detail"

# We cover the four most-common filing categories. Each is a separate
# paginated query. Tune ``PAGE_SIZE`` if you need deeper history.
DEFAULT_CATEGORIES: tuple[str, ...] = (
    "category_ndbg_szsh",   # 年度报告 (Annual report)
    "category_yjdbg_szsh",  # 一季度报告 (Q1 report)
    "category_sjdbg_szsh",  # 三季度报告 (Q3 report)
    "category_bndbg_szsh",  # 半年度报告 (Interim report)
)
PAGE_SIZE = 30

# Extra headers cninfo expects on POST (overrides the base UA/Referer).
CNINFO_EXTRA_HEADERS: dict[str, str] = {
    "Referer": "https://www.cninfo.com.cn/new/commonUrl/pageOfSearch?url=disclosure/list/search",
    "Origin": "https://www.cninfo.com.cn",
    "X-Requested-With": "XMLHttpRequest",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Accept": "application/json, text/plain, */*",
}


class CninfoCrawler(BaseCrawler):
    """Crawl A-share company filings from 巨潮资讯."""

    source_name = "cninfo"
    rate_limit_per_min = 20
    request_timeout = 20.0
    market = "cn_a"
    language = "zh"

    def __init__(
        self,
        *,
        categories: tuple[str, ...] = DEFAULT_CATEGORIES,
        page_size: int = PAGE_SIZE,
        **kwargs,  # forwarded to BaseCrawler
    ) -> None:
        kwargs.setdefault("rate_limit_per_min", self.rate_limit_per_min)
        super().__init__(**kwargs)
        self._categories = categories
        self._page_size = page_size

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    async def crawl(self, *, page_num: int = 1) -> list[RawArticle]:
        """POST one page of filings for every configured category."""
        out: list[RawArticle] = []
        for cat in self._categories:
            out.extend(await self._fetch_one(category=cat, page_num=page_num))
        return out

    async def _fetch_one(self, *, category: str, page_num: int) -> list[RawArticle]:
        """One POST against the disclosure query endpoint."""
        form = {
            "pageNum": str(page_num),
            "pageSize": str(self._page_size),
            "column": "szse",
            "tabName": "fulltext",
            "plate": "",
            "stock": "",
            "searchkey": "",
            "secid": "",
            "category": category,
            "trade": "",
            "seDate": "",
            "sortName": "",
            "sortType": "",
            "isHLtitle": "true",
        }
        resp = await asyncio.to_thread(
            cninfo_request,
            requests.post,
            CNINFO_QUERY_URL,
            data=form,
            headers=CNINFO_EXTRA_HEADERS,
            timeout=15,
        )
        resp.raise_for_status()
        body = resp.json()
        if not isinstance(body, dict) or not isinstance(body.get("announcements"), list):
            raise ValueError("Invalid CNINFO catalogue")
        return self._parse_payload(body)

    def _parse_payload(self, payload) -> list[RawArticle]:
        if not isinstance(payload, dict):
            return []
        announcements = payload.get("announcements") or []
        if not isinstance(announcements, list):
            return []
        out: list[RawArticle] = []
        for item in announcements:
            if not isinstance(item, dict):
                continue
            title = (item.get("announcementTitle") or "").strip()
            # Cninfo title carries an HTML ``<em>...`` highlight wrapper
            # when the search matched against a keyword — strip it.
            title = _strip_html_inline(title)
            adj_url = (item.get("adjunctUrl") or "").strip()
            if not title or not adj_url:
                continue
            # Cninfo's adjunctUrl is a path under static.cninfo.com.cn.
            url = f"http://static.cninfo.com.cn/{adj_url.lstrip('/')}"
            ann_time_ms = item.get("announcementTime")
            parsed_at = _ms_to_dt(ann_time_ms)
            # 2026-07-27: cninfo's ``announcementTime`` is *date-granular* —
            # filings submitted in the evening are stamped at midnight
            # Beijing of the NEXT disclosure day (e.g. crawled 7-27 22:00
            # Beijing, stamped 7-28 00:00 Beijing). Storing that raw value
            # makes the news feed show future-dated articles. Clamp to the
            # crawl time so ``published_at`` is never in the future.
            now = datetime.now(tz=UTC)
            published_at = min(parsed_at, now) if parsed_at is not None else now
            stock_code = (item.get("secCode") or "").strip()
            stock_name = (item.get("secName") or "").strip()
            ann_id = item.get("announcementId")
            # ``announcementId`` may be an int (cninfo's common case) or
            # a stringified form. Normalize to str for the source_id
            # column and fall back to the URL on missing.
            source_id = adj_url if ann_id is None or ann_id == "" else str(ann_id)

            art = RawArticle(
                source=self.source_name,
                source_id=str(source_id) if source_id else adj_url,
                url=url,
                title=title,
                published_at=published_at,
                body=None,
                body_html=None,
                author=None,
                language=self.language,
                market=self.market,
                extra={
                    "stock_code": stock_code,
                    "stock_name": stock_name,
                    "category": item.get("category"),
                    "announcement_id": source_id,
                },
            )
            out.append(art)
        return out

    # Backwards-compat with the spec: ``parse(response)`` accepts a
    # dict (or a ``_Response`` whose ``.text`` parses to JSON).
    async def parse(self, response) -> list[RawArticle]:  # type: ignore[override]
        if isinstance(response, dict):
            return self._parse_payload(response)
        if isinstance(response, _Response):
            try:
                import json as _json
                return self._parse_payload(_json.loads(response.text))
            except Exception as exc:  # noqa: BLE001
                logger.warning("Cninfo parse JSON error: %s", exc)
                return []
        return []

    async def run(self, db) -> int:
        """Fetch, normalize, and persist. Returns inserted row count."""
        from app.services.news.normalizer import NewsNormalizer

        raw_articles = await self.crawl()
        if not raw_articles:
            return 0
        normalizer = NewsNormalizer(db)
        inserted = 0
        for raw in raw_articles:
            try:
                article = normalizer.normalize(raw)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Cninfo normalize failed: %s", exc)
                continue
            if article is not None:
                inserted += 1
        db.commit()
        return inserted


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html_inline(value: str) -> str:
    if not value:
        return ""
    return _HTML_TAG_RE.sub("", value).strip()


def _ms_to_dt(value) -> datetime | None:
    """Convert a millisecond Unix timestamp (cninfo's ``announcementTime``)
    to a UTC-aware :class:`datetime`. Returns ``None`` for invalid input.
    """
    if value is None:
        return None
    try:
        ms = int(value)
    except (TypeError, ValueError):
        return None
    if ms <= 0:
        return None
    seconds = ms / 1000.0
    try:
        return datetime.fromtimestamp(seconds, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None
