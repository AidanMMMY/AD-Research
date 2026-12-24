"""Single-symbol, initial Chinese Q3 filings. No scheduled writes or CNINFO requests."""

import hashlib
import json
import re
from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.data.providers.exchange_provider import ExchangeProvider, exchange_pdf_date
from app.models.cninfo_report import CninfoReport
from app.services.cninfo_report_service import _MAX_TEXT_LEN
from app.services.filing_changes import title_year

_SH = ZoneInfo("Asia/Shanghai")


def _verified_text(content: bytes, code: str, year: int, title: str) -> str:
    import pymupdf

    try:
        with pymupdf.open(stream=content, filetype="pdf") as pdf:
            if pdf.is_repaired or pdf.needs_pass or not 1 <= len(pdf) <= 150:
                raise ValueError("unsupported PDF")
            text = "\n".join(page.get_text() for page in pdf).strip()
    except Exception as exc:
        raise ValueError("无法读取完整的季度报告 PDF") from exc

    cover = re.sub(r"\s", "", text[:1500])
    if (
        len(text) < 1000
        or not re.search(rf"(?:证券|股票|公司)代码[：:]?{code}(?!\d)", cover)
        or f"{year}年第三季度报告" not in cover
        or re.search("第三季度报告(?:摘要|的公告|更正|[（(])", cover)
        or re.sub(r"\s", "", title) not in cover
    ):
        raise ValueError("PDF 未通过证券代码、报告标题或正文长度核对")
    return text[:_MAX_TEXT_LEN]


def inspect_q3(
    provider: ExchangeProvider,
    ts_code: str,
    year: int,
    *,
    url: str | None = None,
    title: str | None = None,
    extract: bool = False,
) -> CninfoReport:
    """Return a detached, validated candidate. Manual URLs require a matching PDF."""
    today = datetime.now(_SH).date()
    if not re.fullmatch(r"(?:(?:60|68)[0-9]{4}\.SH|(?:00|30)[0-9]{4}\.SZ)", ts_code):
        raise ValueError("请使用沪深 A 股代码，例如 600519.SH")
    if not 2000 <= year <= today.year or date(year, 10, 1) > today:
        raise ValueError("三季度尚未结束或财年无效")
    if (url is None) != (title is None):
        raise ValueError("手动核对需要同时提供 --url 和 --title")
    code = ts_code[:6]
    source = "sse" if ts_code.endswith(".SH") else "szse"
    raw = {}
    if url is None:
        rows = provider.announcements(ts_code, date(year, 10, 1), min(today, date(year, 10, 31)))
        matches = [row for row in rows if title_year(row["title"], "q3") == year]
        if len(matches) != 1:
            raise ValueError(f"首屏匹配 {len(matches)} 份，无法确认唯一原版，请人工核对")
        row = matches[0]
        title, url, raw = row["title"], row["url"], row["raw"]
        if exchange_pdf_date(url, ts_code) != row["date"]:
            raise ValueError("目录披露日与附件日期不符")
    elif not extract:
        raise ValueError("手动链接须提供 --extract 以核对 PDF 正文")

    published = exchange_pdf_date(url, ts_code)
    if published > today or published.year != year or published.month != 10:
        raise ValueError("附件日期超出三季报核对区间")
    if (
        not title
        or len(title) > 512
        or title_year(title, "q3") != year
        or not re.fullmatch(rf"[^<>\n]{{0,100}}{year}年第三季度报告(?:全文)?", title)
    ):
        raise ValueError("仅接受中文三季度报告原版")

    source_id = raw.get("ORG_BULLETIN_ID") or raw.get("id") or url.rsplit("/", 1)[1].split(".")[0]
    if not re.fullmatch("[a-zA-Z0-9_-]{1,58}", str(source_id)):
        raise ValueError("公告编号异常")
    details = {"origin": "listing" if raw else "manual", "item": raw, "precision": "day"}
    text = None
    if extract:
        content = provider.download_pdf_bytes(url)
        text = _verified_text(content, code, year, title)
        details.update(sha256=hashlib.sha256(content).hexdigest(), pdf_bytes=len(content))
    return CninfoReport(
        ts_code=ts_code,
        stock_code=code,
        sec_code=code,
        source=source,
        announcement_id=f"{source}-{source_id}",
        announcement_title=title,
        announcement_time=datetime.combine(published, time(23, 59, 59), _SH).astimezone(UTC),
        adjunct_url=url,
        adjunct_type="q3",
        fiscal_year=year,
        fiscal_quarter=3,
        is_periodic=True,
        raw_payload=json.dumps(details, ensure_ascii=False),
        extraction_status="extracted" if text else "pending",
        extracted_text=text,
        extracted_format="text" if text else None,
        extracted_at=datetime.now(UTC) if text else None,
    )


def reconcile_q3(db: Session, candidate: CninfoReport, *, apply: bool = False) -> str:
    """Conservatively skip any existing full report for this fiscal period."""
    report = CninfoReport
    stmt = select(report).where(
        or_(
            report.announcement_id == candidate.announcement_id,
            report.adjunct_url == candidate.adjunct_url,
            (report.stock_code == candidate.stock_code)
            & (report.adjunct_type == "q3")
            & report.announcement_title.contains(str(candidate.fiscal_year)),
        )
    )
    same = None
    for row in db.scalars(stmt.with_for_update() if apply else stmt):
        if (
            row.adjunct_url == candidate.adjunct_url
            and row.ts_code == candidate.ts_code
            and row.source == candidate.source
            and row.announcement_title == candidate.announcement_title
            and row.extraction_status == "pending"
            and row.extracted_text is None
            and not row.file_path
            and not row.md_path
            and candidate.extracted_text
        ):
            same = row
        elif (
            row.announcement_id == candidate.announcement_id
            or row.adjunct_url == candidate.adjunct_url
            or title_year(row.announcement_title, "q3") == candidate.fiscal_year
        ):
            return "already_present"
    if same is not None:
        if apply:
            details = json.loads(same.raw_payload or "{}")
            verified = json.loads(candidate.raw_payload)
            details.update(sha256=verified["sha256"], pdf_bytes=verified["pdf_bytes"])
            same.raw_payload = json.dumps(details, ensure_ascii=False)
            same.extracted_text = candidate.extracted_text
            same.extracted_at = candidate.extracted_at
            same.extraction_status = "extracted"
            same.extracted_format = "text"
        return "enriched" if apply else "would_enrich"
    if apply:
        db.add(candidate)
        db.flush()
    return "inserted" if apply else "would_insert"
