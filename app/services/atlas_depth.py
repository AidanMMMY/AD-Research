"""Issuer-scoped evidence. No downloads, PDF parsing or full-text reads on page views."""

import hashlib
import json
import re
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.data.providers.exchange_provider import exchange_pdf_date
from app.data.providers.sec_edgar_provider import SecEdgarProvider
from app.models.cninfo_report import CninfoReport as Report
from app.models.etf import ETFInfo
from app.models.sec_filing import SecFiling
from app.services import atlas_depth_cash
from app.services.cninfo_report_service import _DEFAULT_PDF_DIR
from app.services.filing_changes import _source_url, title_year
from app.services.filing_evidence import MAX_PDF, REVISION, physical
from app.services.sec_filing_service import filing_index, reportable_issuer

_VERIFIED = json.loads(Path(__file__).with_name("atlas_verified.json").read_text(encoding="utf8"))
_CN = ZoneInfo("Asia/Shanghai")
_VERSION_LIMIT = 100
_SOURCES = {"cninfo": "巨潮资讯", "sse": "上交所", "szse": "深交所", "eastmoney": "东方财富"}
_GUIDE = {
    "annual": "查管理层讨论与分析，核对主营业务、产品收入及分类变化。",
    "semi": "查上半年分产品披露，与上年同期按相同口径对照。",
    "q1": "查一季度收入和销售收现，区分收入确认与现金流入。",
    "q3": "核对第三季度单季及前三季度累计数据，注意区分两个期间。",
}


def _date(row) -> str:
    stamp = row.announcement_time
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=_CN)
    return stamp.astimezone(_CN).date().isoformat()


def _link(row) -> str | None:
    url = _source_url(row.adjunct_url or "")
    if not url:
        return None
    if row.source == "cninfo" and re.fullmatch("[0-9]+", row.announcement_id):
        expected = f"https://static.cninfo.com.cn/finalpage/{_date(row)}/{row.announcement_id}.PDF"
        if url.lower() == expected.lower():
            return url
    if (row.source, row.ts_code[-2:]) in {("sse", "SH"), ("szse", "SZ")}:
        try:
            if exchange_pdf_date(url, row.ts_code).isoformat() == _date(row):
                return url
        except ValueError:
            return None
    return None


def _signature(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


@lru_cache(maxsize=32)
def _digest(path: Path, signature: tuple) -> str | None:
    # Cache a digest only for an unchanged file, never a symbol's verification status.
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return digest if _signature(path) == signature else None


def _matches_pdf(row, sample) -> bool:
    try:
        state, path = physical(row, _DEFAULT_PDF_DIR)
        if state != "online":
            return False
        signature = _signature(path)
        size = signature[2]
        return (
            0 < size <= MAX_PDF
            and row.file_size in (None, size)
            and _digest(path, signature) == sample["sha256"]
        )
    except (OSError, RuntimeError, ValueError):
        return False


def _annual_version(row, year: int) -> bool:
    # A correction notice may have neither a periodic flag nor the right fiscal year.
    title = re.sub(r"\s|<[^>]*>", "", row.announcement_title)
    if title_year(title, "annual") == year:
        return True
    return (
        "英文" not in title
        and bool(re.search("(?<!半)(?:年报|年度报告|年度财务报告)", title))
        and bool(REVISION.search(title) or re.search("取消|撤销|撤回|作废|重述", title))
        and (str(year) in title or not re.search(r"(?:19|20)[0-9]{2}年", title))
    )


def _original(rows, sample):
    if not sample or len(rows) > _VERSION_LIMIT:
        return None
    versions = [r for r in rows if _annual_version(r, sample["year"])]
    if len(versions) != 1:
        return None
    row = versions[0]
    if (
        row.name != sample["name"]
        or row.stock_code != row.ts_code[:6]
        or row.sec_code not in (None, "", row.stock_code)
        or row.source != "cninfo"
        or row.announcement_id != sample["announcement"]
        or _date(row) != sample["date"]
        or not row.is_periodic
        or row.adjunct_type != "annual"
        or row.fiscal_year != sample["year"]
        or title_year(row.announcement_title, "annual") != sample["year"]
        or REVISION.search(row.announcement_title)
        or not (url := _link(row))
        or not _matches_pdf(row, sample)
    ):
        return None
    return url


def _reviewed(sample, url):
    return {
        "title": sample["title"],
        "detail": sample["detail"],
        "limit": sample["limit"],
        "label": f"巨潮资讯 · {sample['year']} 年报 · 人民币 · PDF 第 {sample['page']} 页",
        "date": sample["date"],
        "url": f"{url}#page={sample['page']}",
        "basis": "verified",
    }


def _catalogue(db: Session, code: str, *, versions: bool, cutoff: datetime | None = None):
    stmt = (
        select(
            Report.id,
            Report.ts_code,
            Report.stock_code,
            Report.sec_code,
            Report.announcement_id,
            Report.announcement_title,
            Report.announcement_time,
            Report.created_at,
            Report.updated_at,
            Report.extracted_at,
            Report.extraction_status,
            Report.adjunct_url,
            Report.source,
            Report.is_periodic,
            Report.adjunct_type,
            Report.fiscal_year,
            Report.file_path,
            Report.file_size,
            ETFInfo.name,
        )
        .join(ETFInfo, ETFInfo.code == Report.ts_code)
        .where(Report.ts_code == code, Report.announcement_time <= datetime.now(_CN))
        .order_by(Report.announcement_time.desc(), Report.id.desc())
    )
    if cutoff is not None:
        stmt = stmt.where(Report.announcement_time <= cutoff, Report.created_at <= cutoff)
    if not versions:
        stmt = stmt.where(Report.is_periodic.is_(True)).limit(3)
    else:
        stmt = stmt.limit(_VERSION_LIMIT + 1)
    return db.execute(stmt).all()


def _cn(db: Session, code: str, *, rows=None) -> list[dict]:
    sample = _VERIFIED.get(code) or atlas_depth_cash.EXTRA_ANNUAL.get(code)
    if rows is None:
        rows = _catalogue(db, code, versions=bool(sample))
    original = _original(rows, sample)
    items = []
    if original:
        if code in _VERIFIED:
            items.append(_reviewed(sample, original))
        report_id = next(r.id for r in rows if r.announcement_id == sample["announcement"])
        if checked := atlas_depth_cash.entry(sample, original, code, report_id):
            items.append(checked)
    verified = bool(items)
    for row in rows:
        if (
            (not row.is_periodic and not (sample and _annual_version(row, sample["year"])))
            or row.stock_code != code[:6]
            or row.sec_code not in (None, "", row.stock_code)
            or (verified and row.announcement_id == sample["announcement"])
        ):
            continue
        url = _link(row)
        guide = _GUIDE.get(row.adjunct_type, "查原公告，核对报告期与披露范围。")
        if REVISION.search(row.announcement_title):
            guide = "对读原版与本次说明，核对哪些项目、金额或口径发生变化。"
        caution = "目录未验证业务细节。"
        if not url:
            caution = "原件链接未核实。"
        elif sample and not original and row.announcement_id == sample["announcement"]:
            caution = "原件或版本核对未通过，暂不展示核验数字。"
        items.append(
            {
                "title": row.announcement_title,
                "detail": guide,
                "limit": caution,
                "label": _SOURCES.get(row.source, "来源待核") + " · 披露日",
                "date": _date(row),
                "url": url,
                "basis": "directory",
            }
        )
        if len(items) == 3:
            break
    return items


def _us(db: Session, ticker: str) -> list[dict]:
    cik = SecEdgarProvider.cached_tickers().get(ticker)
    if not cik or not re.fullmatch("[0-9]{10}", cik) or not int(cik):
        return []
    m = SecFiling
    rows = db.execute(
        select(m.form_type, m.filing_date, m.report_period, m.accession_number)
        .where(
            reportable_issuer(),
            m.ticker == ticker,
            m.cik == cik,
            m.source == "sec_edgar",
            m.filing_date <= datetime.now(ZoneInfo("America/New_York")).date(),
        )
        .order_by(m.filing_date.desc(), m.id.desc())
        .limit(3)
    )
    items = []
    for row in rows:
        period = row.report_period
        period_label = (
            f"报告期末 {period}" if period and period <= row.filing_date else "报告期末待核"
        )
        items.append(
            {
                "title": f"{ticker} · {row.form_type} · {period_label}",
                "detail": f"申报主体 CIK {cik} · 申报编号 {row.accession_number}",
                "limit": "仅为申报目录，业务分部与股类口径须查原件。同日申报不推定先后。",
                "label": "SEC EDGAR · 申报日",
                "date": row.filing_date.isoformat(),
                "url": filing_index(cik, row.accession_number),
                "basis": "directory",
            }
        )
    return items


def depth(db: Session, code: str) -> list[dict]:
    """At most three reviewed excerpts and recent directory entries combined for an eligible stock."""
    if re.fullmatch(r"[0-9]{6}\.(SH|SZ)", code):
        return _cn(db, code)
    if re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}\.US", code):
        return _us(db, code[:-3])
    return []
