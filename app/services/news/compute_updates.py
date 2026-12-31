"""Evidence after a fixed research baseline. No account reads, scraping or inference."""

import hashlib
import re
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.sec_filing import SecFiling
from app.services.news._model_loader import NewsArticle
from app.services.sec_filing_service import filing_index

_SH = ZoneInfo("Asia/Shanghai")
_NY = ZoneInfo("America/New_York")
_ISSUERS = {
    "TER": ("0000097210", {"teradyne", "teradyne inc", "teradyne inc ma"}),
    "WEC": ("0000783325", {"wec energy group", "wec energy group inc"}),
}
_WEC_VERSION = "0000783325-26-000117"
_TER_ARTICLE = 9676718
_TER_TEXT = "ba86834f05498dc4ad74c3ff836d5a6d2c09fd41b39effdf436168983cd696ad"
_CHANNELS = ("yahoo_finance", "digitimes", "global_eastmoney_rss")
_COUNT = 240


def _reviewed(db, baseline, end):
    # The 12/4 exhibit is a previously reviewed public reference, not an
    # archived local 8-K. Be conservative until that publisher day has ended.
    local = end.astimezone(_NY).date()
    if baseline < date(2026, 12, 4) < local:
        yield {
            "symbol": "WEC.US",
            "kind": "exhibit",
            "date": "2026-12-04",
            "version": _WEC_VERSION,
            "title": "Ozaukee 输电申请材料齐备",
            "basis": "外部原件 · WEC 附件 99.1 第 13 页",
            "detail": "12 月 2 日确认申请材料齐备，支持 Port Washington 园区许可流程推进。未证明获批、送电或实际负荷。第 12 页微软项目的预测维持不变。",
            "url": "https://www.sec.gov/Archives/edgar/data/783325/000078332526000117/a122026decemberupdatedfi.htm",
        }
    # Verify the stored copy, not a translated summary, a price target or a
    # duplicate headline. Stop using this reading if the underlying text changes.
    a = NewsArticle
    end_utc = end.astimezone(UTC).replace(tzinfo=None)
    row = db.execute(
        select(a.id, a.published_at, a.full_content).where(
            a.id == _TER_ARTICLE,
            a.duplicate_of.is_(None),
            a.source == "yahoo_finance",
            a.url.startswith(
                "https://www.tikr.com/blog/teradyne-is-down-53-from-its-june-high-what-will-it-take-to-get-back-to-480?"
            ),
            a.title.startswith("Teradyne Is Down 55% From Its June High.", autoescape=True),
            a.ai_cleanup_status == "cleaned",
            a.published_at == datetime(2026, 12, 30, 19, 6, 43),
            a.published_at <= end_utc,
            a.fetched_at <= end_utc,
            a.full_content_fetched_at <= end_utc,
        )
    ).one_or_none()
    if not row or hashlib.sha256((row.full_content or "").encode()).hexdigest() != _TER_TEXT:
        return
    yield {
        "symbol": "TER.US",
        "kind": "secondary",
        "date": row.published_at.replace(tzinfo=UTC).astimezone(_SH).date().isoformat(),
        "version": f"{row.id} · {_TER_TEXT[:12]}",
        "title": "积压订单走高，仍缺晶圆测试新单数据",
        "basis": "站内报道 · TIKR 经 Yahoo Finance · 原文检索 backlog",
        "detail": "报道转述 11 月底管理层称积压订单创纪录。供给受限也可能造成积压。这是对早先言论的转述，不能证明 12 月新增订单、单一机型销量或客户归属。",
        "url": f"/news/{row.id}",
    }


def _filings(db, baseline, end):
    f = SecFiling
    for ticker, (cik, names) in _ISSUERS.items():
        rows = db.execute(
            select(f.accession_number, f.form_type, f.company_name, f.filing_date)
            .where(
                f.ticker == ticker,
                f.cik == cik,
                f.source == "sec_edgar",
                f.form_type.in_(("10-Q", "10-K", "8-K", "10-Q/A", "10-K/A", "8-K/A")),
                f.filing_date > baseline,
                f.filing_date < end.astimezone(_NY).date(),
                f.created_at <= end,
                f.updated_at <= end,
            )
            .order_by(f.filing_date.desc(), f.id.desc())
            .limit(12)
        )
        for row in rows:
            name = re.sub(r"[^a-z0-9]+", " ", (row.company_name or "").lower()).strip()
            url = filing_index(cik, row.accession_number)
            if not url or name not in names or row.accession_number == _WEC_VERSION:
                continue
            yield {
                "symbol": ticker + ".US",
                "kind": "filing",
                "date": row.filing_date.isoformat(),
                "version": row.accession_number,
                "title": f"{ticker} · {row.form_type}"
                + (" 修订申报" if row.form_type.endswith("/A") else " 申报目录"),
                "basis": "SEC EDGAR · CIK " + cik,
                "detail": "只核对了主体和申报目录。请查报告期、正本或修订内容和具体页码，未确认有同口径变化。",
                "url": url,
            }


def _issuer(title):
    if (
        re.search(r"\bteradyne\b|泰瑞达|泰瑞達", title, re.I)
        and re.search(r"wafer (?:test|prob)|晶圆测试|晶圓測試", title, re.I)
        and re.search(r"\b(?:orders?|bookings?|cancellations?)\b|订单|訂單|撤单", title, re.I)
    ):
        return "TER.US"
    if (
        re.search(r"\bWEC Energy(?: Group)?\b", title, re.I)
        and re.search(r"Ozaukee|Port Washington", title, re.I)
        and re.search(r"transmission|输电", title, re.I)
        and re.search(r"permit|approv|application|denied|delay|reject|许可|批复|延期", title, re.I)
    ):
        return "WEC.US"
    return None


def _headlines(db, baseline, end):
    # Each query uses (source, published_at); never scan unbounded ticker matches.
    after = datetime.combine(baseline + timedelta(days=1), datetime.min.time(), tzinfo=_SH)
    start = max(after, end - timedelta(days=30)).astimezone(UTC).replace(tzinfo=None)
    until = end.astimezone(UTC).replace(tzinfo=None)
    a = NewsArticle
    seen = set()
    for source in _CHANNELS:
        rows = db.execute(
            select(a.id, a.title, a.published_at)
            .where(
                a.source == source,
                a.id != _TER_ARTICLE,
                a.duplicate_of.is_(None),
                a.published_at.between(start, until),
                a.fetched_at <= until,
            )
            .order_by(a.published_at.desc(), a.id.desc())
            .limit(_COUNT)
        )
        for row in rows:
            code = _issuer(row.title)
            key = " ".join(row.title.casefold().split())
            if not code or key in seen:
                continue
            seen.add(key)
            risk = re.search(
                r"cancel|reject|denied|declin|delay|延期|取消|撤单|否决|下滑", row.title, re.I
            )
            yield {
                "symbol": code,
                "kind": "headline",
                "date": row.published_at.replace(tzinfo=UTC).astimezone(_SH).date().isoformat(),
                "version": str(row.id),
                "title": row.title,
                "basis": source + (" · 优先查反例" if risk else " · 标题命中"),
                "detail": "仅供查原文。需确认同一项目或产品、事件日期和口径，转述、否认与转载不作独立证实。",
                "url": f"/news/{row.id}",
            }


def compute_updates(db: Session, baseline: str, now: datetime | None = None) -> dict:
    if baseline not in {"2026-11-07", "2026-12-05"}:
        raise ValueError("Unknown baseline")
    day = date.fromisoformat(baseline)
    end = (now or datetime.now(UTC)).astimezone(UTC)
    if end.astimezone(_SH).date() <= day:
        raise ValueError("Baseline has not closed")
    items = list(_reviewed(db, day, end))
    for stream in (_filings, _headlines):
        candidates = sorted(stream(db, day, end), key=lambda row: row["date"], reverse=True)
        for symbol in ("TER.US", "WEC.US"):
            items.extend([row for row in candidates if row["symbol"] == symbol][:2])
    return {"baseline": baseline, "as_of": end.astimezone(_SH).isoformat(), "items": items}
