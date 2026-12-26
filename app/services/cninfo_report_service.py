"""Cninfo periodic report service.

Coordinates fetching announcements from the upstream cninfo API, writing
metadata into ``cninfo_reports``, downloading PDFs on demand, and
extracting a text preview.

Metadata scans propagate upstream and write failures to the caller.
PDF extraction is best-effort and separate from metadata ingestion.
"""

import logging
import os
import re
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from zoneinfo import ZoneInfo

import requests
from sqlalchemy import and_, distinct, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.config import get_settings
from app.data.providers.cninfo_provider import CninfoProvider
from app.data.providers.disclosure_http import cninfo_request
from app.data.providers.exchange_provider import ExchangeProvider
from app.data.providers.tushare_provider import TushareProvider
from app.models.cninfo_report import CninfoReport
from app.models.etf import ETFInfo
from app.services import filing_evidence as evidence
from app.services.filing_period import period_year, year_expression

logger = logging.getLogger(__name__)


# Local PDF storage directory.  Defaults to ``/data/alloy-research/cninfo_pdfs``
# (matches the deploy volume mount) but can be overridden via env.
_DEFAULT_PDF_DIR = Path(os.environ.get("CNINFO_PDF_DIR") or "/data/alloy-research/cninfo_pdfs")

# Markdown 存档目录（B2，2026-08-03）。对齐 PDF 目录的写法：
# 生产 compose 挂 named volume，本地可用 CNINFO_MD_DIR 覆盖。
_DEFAULT_MD_DIR = Path(os.environ.get("CNINFO_MD_DIR") or "/data/alloy-research/cninfo_md")

# Historical cut-off used only to flag earlier extractions for review.
_MAX_TEXT_LEN = 200_000

# Markdown 产物的入库上限。保险丝：实测最大年报 md ~31 万字符，
# 200 万只防失控（异常 PDF 输出爆量时保护 DB 行）。
_MAX_MD_LEN = 2_000_000

# Text preview length returned in the detail endpoint (500 chars).
_PREVIEW_LEN = 500


# ---------------------------------------------------------------------------
# Lazy / fault-tolerant PDF text extraction
# ---------------------------------------------------------------------------


class ParsedText(str):
    """Preserve compatibility with the existing text parser API."""

    def __new__(cls, value, engine):
        parsed = super().__new__(cls, value)
        parsed.engine = engine
        return parsed


def extract_text_with_pdfplumber(file_path: Path) -> str:
    """Extract text using pdfplumber. Returns concatenated page text."""
    import pdfplumber

    pieces: list[str] = []
    with pdfplumber.open(str(file_path)) as pdf:
        for page in pdf.pages:
            try:
                pieces.append(page.extract_text() or "")
            except Exception as exc:  # pragma: no cover - per-page fault
                logger.warning("pdfplumber page failed: %s", exc)
    return "\n".join(pieces)


def extract_text_with_pypdf2(file_path: Path) -> str:
    """Fallback text extractor using pypdf2 / PyPDF2 / pypdf."""
    # ``pypdf`` is the maintained successor to PyPDF2; both expose the
    # same ``PdfReader`` interface.
    try:
        import pypdf  # type: ignore

        reader = pypdf.PdfReader(str(file_path))
        return ParsedText("\n".join((page.extract_text() or "") for page in reader.pages), "pypdf")
    except ImportError:
        try:
            import PyPDF2  # type: ignore

            reader = PyPDF2.PdfReader(str(file_path))
            return ParsedText(
                "\n".join((page.extract_text() or "") for page in reader.pages), "PyPDF2"
            )
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "No PDF text extractor available — install pdfplumber or pypdf"
            ) from exc


def extract_text_with_pdfminer(file_path: Path) -> str:
    """Final fallback using pdfminer.six (no PyPDF2 dep required)."""
    from pdfminer.high_level import extract_text as _extract_text

    return _extract_text(str(file_path))


def extract_text(file_path: Path) -> str:
    """Best-effort PDF text extraction.

    Tries pdfplumber first (cleanest layout), then pypdf / PyPDF2, then
    pdfminer.six.  Raises ``RuntimeError`` if none of the libraries are
    installed.
    """
    try:
        return ParsedText(extract_text_with_pdfplumber(file_path), "pdfplumber")
    except ImportError:
        pass
    except Exception as exc:  # pragma: no cover - per-document fault
        logger.warning("pdfplumber failed for %s: %s", file_path, exc)

    try:
        return extract_text_with_pypdf2(file_path)
    except ImportError:
        pass
    except Exception as exc:  # pragma: no cover - per-document fault
        logger.warning("pypdf/PyPDF2 failed for %s: %s", file_path, exc)

    try:
        return ParsedText(extract_text_with_pdfminer(file_path), "pdfminer.six")
    except ImportError as exc:
        raise RuntimeError(
            "No PDF text extractor available — install pdfplumber / pypdf / pdfminer.six"
        ) from exc


# ---------------------------------------------------------------------------
# Markdown extraction (pymupdf4llm, B2 2026-08-03)
# ---------------------------------------------------------------------------

# pymupdf4llm 偶发输出少量行内 HTML 标签（高亮 <mark>、下划线 <u>、
# 换行 <br>）。保守替换：<mark>/<u> 成对剥掉，<br> 转换行符。
_HTML_TAG_RE = re.compile(r"</?(mark|u)>", re.IGNORECASE)
_HTML_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)


def _strip_html_tags(md: str) -> str:
    """剥掉 markdown 产物中偶发的 <mark>/<u>/<br> 标签。"""
    md = _HTML_BR_RE.sub("\n", md)
    return _HTML_TAG_RE.sub("", md)


def extract_markdown(file_path: Path) -> str:
    """Best-effort PDF → Markdown 提取（B2 主路径）。

    主引擎 pymupdf4llm.to_markdown（表格保真、标题层级、阅读顺序）；
    任何异常（含 ImportError，例如镜像未装依赖）都回退到现有
    ``extract_text`` 纯文本级联——此时产物退化为无格式纯文本
    （格式降级，但内容仍可用）。实测 3 个 pymupdf 打不开的 PDF
    （0.026%）即自然走这条回退路径。
    """
    try:
        import pymupdf4llm

        md = pymupdf4llm.to_markdown(str(file_path))
        clean = _strip_html_tags(md or "")
        if clean.strip():
            return ParsedText(clean, "pymupdf4llm")
    except ImportError:
        logger.warning(
            "pymupdf4llm not installed — falling back to plain text for %s",
            file_path,
        )
    except Exception as exc:
        logger.warning(
            "pymupdf4llm failed for %s: %s — falling back to plain text",
            file_path,
            exc,
        )
    plain = extract_text(file_path)
    return ParsedText(_strip_html_tags(plain or ""), getattr(plain, "engine", "plain"))


# ---------------------------------------------------------------------------
# Universe helpers
# ---------------------------------------------------------------------------


def get_hs300_cs500_universe(
    ts_token: str | None = None,
    batch_size: int = 800,
) -> list[str]:
    """Return up to ``batch_size`` ts_codes drawn from HS300 + CS500.

    Falls back to ``stock_basic`` (long history) when index constituents
    aren't available — free-tier Tushare users typically don't have
    access to ``index_weight``.  In both cases we cap the result at
    ``batch_size`` so the first run doesn't blow the rate budget.
    """
    ts = ts_token or get_settings().tushare_token
    provider = TushareProvider()
    seen: set[str] = set()

    if ts:
        for index_code in ("000300.SH", "000905.SH"):
            try:
                weights = provider.fetch_index_weight(index_code=index_code)
                for row in weights or []:
                    code = row.get("con_code") or row.get("ts_code")
                    if code:
                        seen.add(str(code))
            except Exception as exc:  # pragma: no cover - free-tier fallthrough
                logger.info(
                    "index_weight(%s) unavailable: %s — falling back to stock_basic",
                    index_code,
                    exc,
                )

    if not seen and ts:
        try:
            df = provider.fetch_stock_basic(list_status="L")
            for _, row in df.iterrows():
                code = row.get("ts_code")
                if code:
                    seen.add(str(code))
        except Exception as exc:  # pragma: no cover
            logger.warning("stock_basic fallback failed: %s", exc)

    # Sort for stable ordering across runs and cap to batch_size.
    return sorted(seen)[:batch_size]


def get_all_org_id_universe() -> list[str]:
    """Return the full A-share universe from the cninfo org-id lookup table.

    Reads ``app/data/static/cninfo_org_ids.json`` and returns every
    ts_code that maps to a valid cninfo orgId.  This is the universe
    used by the daily pipeline and offline metadata validation.
    """
    import json
    from pathlib import Path

    path = Path(__file__).parent.parent / "data" / "static" / "cninfo_org_ids.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise RuntimeError("cninfo: unavailable static stock universe") from None
    if not isinstance(data, dict):
        raise RuntimeError("cninfo: invalid static stock universe")
    codes = sorted(k for k in data if re.fullmatch(r"[0-9]{6}\.(?:SH|SZ|BJ)", k))
    if not codes or len({key[:6] for key in codes}) != len(codes):
        raise RuntimeError("cninfo: missing or ambiguous stock universe")
    logger.info("cninfo full universe: %d stocks from org-id lookup", len(codes))
    return codes


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


_SHANGHAI = ZoneInfo("Asia/Shanghai")


def parse_announcement_time(value: Any) -> datetime:
    """Interpret date-only and naive values as local exchange time."""
    try:
        if isinstance(value, str):
            value = int(value) if value.isdigit() else datetime.fromisoformat(value)
        if isinstance(value, int | float) and value > 0:
            value = datetime.fromtimestamp(value / 1000 if value > 1e11 else value, tz=UTC)
        if not isinstance(value, datetime):
            raise ValueError
        local = (
            value.replace(tzinfo=_SHANGHAI) if value.tzinfo is None else value.astimezone(_SHANGHAI)
        )
        if local.year < 1990:
            raise ValueError
        return local
    except (ValueError, OverflowError, OSError):
        raise ValueError("cninfo: invalid announcement time") from None


def cninfo_values(
    record: dict[str, Any], ts_code: str, stock_code: str, org_id: str
) -> dict[str, Any]:
    if str(record.get("sec_code")) != stock_code or ts_code.split(".")[0] != stock_code:
        raise RuntimeError("cninfo: security code mismatch")
    if record.get("source", "cninfo") != "cninfo":
        raise ValueError("cninfo: unexpected source")
    announcement_time = parse_announcement_time(record.get("announcement_time"))
    # Revisions often appear years later. The title outranks the publication date.
    title = re.sub(r"\s|<[^>]*>", "", record["announcement_title"])
    match = re.search(
        r"((?:19|20)[0-9]{2})(?=年(?:年度|度)?报告|年报|年?(?:半年度?|第?[一三13]季度?)报)",
        title,
    )
    fiscal_year = (
        int(match[1])
        if match
        else announcement_time.year - int(record.get("adjunct_type") == "annual")
    )

    import json as _json

    raw_payload_json = _json.dumps(record.get("raw_payload") or {}, ensure_ascii=False)

    return {
        "ts_code": ts_code,
        "stock_code": stock_code,
        "org_id": org_id,
        "sec_code": record.get("sec_code"),
        "announcement_id": record["announcement_id"],
        "announcement_title": record["announcement_title"],
        "adjunct_url": record["adjunct_url"],
        "announcement_time": announcement_time,
        "adjunct_type": record.get("adjunct_type") or "other",
        "is_periodic": bool(record.get("is_periodic", True)),
        "fiscal_year": fiscal_year,
        "fiscal_quarter": record.get("fiscal_quarter"),
        "source": "cninfo",
        "raw_payload": raw_payload_json,
    }


def _store_pdf(response: requests.Response, target: Path) -> int:
    """Validate complete stream and never replace a different original."""
    limit = 64 * 1024 * 1024
    size = 0
    partial = None
    try:
        with NamedTemporaryFile(dir=target.parent, delete=False) as fh:
            partial = Path(fh.name)
            for block in response.iter_content(chunk_size=65536):
                size += len(block)
                if size > limit:
                    raise ValueError("PDF exceeds 64 MiB")
                fh.write(block)
            fh.seek(0)
            if fh.read(5) != b"%PDF-":
                raise ValueError("missing PDF header")
            fh.seek(max(0, size - 1024))
            if b"%%EOF" not in fh.read():
                raise ValueError("missing PDF trailer")
        # Keep a differing existing original for investigation, never overwrite.
        try:
            os.link(partial, target)
        except FileExistsError:
            if (
                target.is_symlink()
                or target.stat().st_size != size
                or evidence.sha(target.read_bytes()) != evidence.sha(partial.read_bytes())
            ):
                raise ValueError("different original already stored") from None
    finally:
        if partial:
            partial.unlink(missing_ok=True)
    return size


class CninfoReportService:
    """High-level orchestration around the cninfo provider + ORM."""

    def __init__(self, db: Session, provider: CninfoProvider | None = None) -> None:
        self.db = db
        self.provider = provider or CninfoProvider()
        self.market_scan_counts: dict[str, int] = {}

    # ------------------------------------------------------------------
    # Fetch + upsert
    # ------------------------------------------------------------------

    def fetch_for_stock(
        self,
        ts_code: str,
        start_date: date,
        end_date: date,
    ) -> int:
        """Fetch all four periodic reports for one ``ts_code`` and upsert.

        Returns the number of rows newly written (or refreshed via the
        ON CONFLICT branch).  Returns 0 if ``ts_code`` is not in the
        org-id lookup table (we don't try to guess).
        """
        org_id = self.provider.get_org_id(ts_code)
        if not org_id:
            logger.info("cninfo: no orgId for %s — skipping", ts_code)
            return 0

        stock_code = ts_code.split(".")[0]

        raw_records = self.provider.fetch_periodic_reports(
            org_id=org_id, start_date=start_date, end_date=end_date, strict=True
        )
        return sum(self._upsert(record, ts_code, stock_code, org_id) for record in raw_records)

    def refresh_market_reports(self, start: date, end: date) -> int:
        """Join a category scan to the configured A-share universe by security code."""
        self.market_scan_counts = {}
        codes = {code.split(".")[0]: code for code in get_all_org_id_universe()}
        if not codes:
            raise RuntimeError("cninfo: missing stock universe")
        rows = self.provider.fetch_market_reports(start, end)
        self.market_scan_counts = {
            "scanned": len(rows),
            "expected": sum(str(r["sec_code"]) in codes for r in rows),
            "actual": 0,
        }
        if rows and not self.market_scan_counts["expected"]:
            raise RuntimeError("cninfo: no security matched the stock universe")
        written = 0
        for row in rows:
            stock = str(row["sec_code"])
            code = codes.get(stock)
            if code:
                org = row["org_id"] or self.provider.get_org_id(code)
                if not org:
                    raise RuntimeError(f"cninfo: missing org id for {code}")
                written += self._upsert(row, code, stock, org)
                self.market_scan_counts["actual"] = written
        return written

    def fetch_hs300_cs500_reports(
        self,
        start_date: date,
        end_date: date,
        batch_size: int = 50,
        universe: list[str] | None = None,
    ) -> int:
        """Walk the HS300 + CS500 universe and pull periodic reports.

        ``batch_size`` here is a *per-request* cap — we process every
        stock in the universe but only fetch ``batch_size`` at a time to
        avoid holding a single giant response.  Returns the total number
        of rows upserted.
        """
        codes = universe if universe is not None else get_hs300_cs500_universe(batch_size=800)
        if not codes:
            logger.warning("cninfo: empty universe — nothing to fetch")
            return 0

        total = 0
        for code in codes:
            try:
                total += self.fetch_for_stock(code, start_date, end_date)
            except Exception as exc:
                logger.warning("cninfo loop failed for %s: %s", code, exc)
                continue
        return total

    # ------------------------------------------------------------------
    # PDF download
    # ------------------------------------------------------------------

    def download_pdf(self, report_id: int) -> Path | None:
        """Download the PDF for one report, returning the local path.

        Writes to ``{CNINFO_PDF_DIR}/{ts_code}/{announcement_id}.pdf`` and
        updates ``file_path`` / ``file_size`` on the ORM row.  Returns
        ``None`` if the report doesn't exist, has no URL, or the
        upstream returns a non-200 response.
        """
        report = self.db.get(CninfoReport, report_id)
        if report is None:
            return None

        if report.source != "cninfo":
            return None
        match = re.fullmatch(
            r"(?:https?://static\.cninfo\.com\.cn/|/)?(finalpage/[0-9-]+/[0-9]+\.pdf)",
            report.adjunct_url or "",
            re.I,
        )
        if (
            not match
            or not report.announcement_id.isdigit()
            or Path(match[1]).stem != report.announcement_id
            or not re.fullmatch(r"[0-9]{6}\.(?:SH|SZ|BJ)", report.ts_code)
        ):
            return None
        url = f"https://static.cninfo.com.cn/{match[1]}"

        target_dir = _DEFAULT_PDF_DIR / report.ts_code
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:  # pragma: no cover - permissions
            logger.warning("cninfo: cannot mkdir %s: %s", target_dir, exc)
            return None

        target = target_dir / f"{report.announcement_id}.pdf"
        if report.extracted_text or (report.file_path and not Path(report.file_path).is_file()):
            return None

        try:
            with cninfo_request(
                requests.get, url, timeout=30, stream=True, allow_redirects=False
            ) as resp:
                if resp.status_code != 200:
                    logger.warning(
                        "cninfo download HTTP %s for %s",
                        resp.status_code,
                        url,
                    )
                    return None
                size = _store_pdf(resp, target)
        except (requests.RequestException, OSError, ValueError) as exc:
            logger.warning("cninfo download error for %s: %s", url, exc)
            return None

        report.file_path = str(target)
        report.file_size = size
        if not report.extracted_text:
            report.extraction_status = "downloaded"
        self.db.add(report)
        self.db.commit()
        return target

    # ------------------------------------------------------------------
    # Fallback PDF download (exchange → cninfo)
    # ------------------------------------------------------------------

    # Re-use cninfo's PDF directory layout so fallback hits the same
    # path the original ``download_pdf`` would have produced —
    # downstream code (extraction, API) needs no special-casing.
    def download_with_fallback(
        self,
        report_id: int,
        *,
        exchange_provider: ExchangeProvider | None = None,
    ) -> dict[str, Any]:
        """Try cninfo first; if it returns ``None``, walk SSE / SZSE /
        BSE listing pages and download from there.

        Returns::

            {
                "path": Path | None,
                "source": "cninfo" | "sse" | "szse" | "bse" | None,
                "fallback_used": bool,
                "error": str | None,  # only set when both failed
            }

        The ORM row's ``source`` and ``file_path`` / ``file_size``
        columns are kept in sync — so the rest of the pipeline
        (text extraction, the detail API) can't tell which channel
        the PDF originally came from.
        """
        report = self.db.get(CninfoReport, report_id)
        if report is None:
            return {
                "path": None,
                "source": None,
                "fallback_used": False,
                "error": "report not found",
            }

        if (
            report.source != "cninfo"
            or report.extracted_text
            or report.file_path
            or not report.announcement_id.isdigit()
            or not re.fullmatch(r"[0-9]{6}\.(?:SH|SZ|BJ)", report.ts_code)
        ):
            return {
                "path": None,
                "source": None,
                "fallback_used": False,
                "error": "not a cninfo announcement",
            }

        # Step 1: try the original cninfo URL via the existing
        # helper.  Its return value already walks the path-writing +
        # DB-update flow; we just inspect the side effects.
        try:
            path = self.download_pdf(report_id)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("cninfo download raised for %s: %s", report_id, exc)
            path = None

        if path is not None:
            # cninfo succeeded — make sure source is normalised to
            # 'cninfo' even if a prior fallback run wrote 'szse' etc.
            report.source = "cninfo"
            try:
                self.db.add(report)
                self.db.commit()
            except Exception:  # pragma: no cover - defensive
                self.db.rollback()
            return {
                "path": path,
                "source": "cninfo",
                "fallback_used": False,
                "error": None,
            }

        # Step 2: cninfo failed — try the official exchange listing.
        target_dir = _DEFAULT_PDF_DIR / report.ts_code
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:  # pragma: no cover - permissions
            logger.warning("cannot mkdir %s: %s", target_dir, exc)
            return {
                "path": None,
                "source": None,
                "fallback_used": False,
                "error": f"mkdir failed: {exc}",
            }
        target = target_dir / f"{report.announcement_id}.pdf"

        ann_dt = report.announcement_time
        ann_date = parse_announcement_time(ann_dt).date() if ann_dt else None
        if ann_date is None:
            return {
                "path": None,
                "source": None,
                "fallback_used": False,
                "error": "no announcement_time",
            }

        provider = exchange_provider or ExchangeProvider()
        try:
            url = provider.find_report_pdf(
                report.ts_code,
                ann_date,
                title_hint=report.announcement_title,
                tolerance_days=0,
            )
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("ExchangeProvider error for %s: %s", report.ts_code, exc)
            url = None

        if not url:
            logger.info(
                "fallback: no exchange PDF for %s ann=%s on %s",
                report.ts_code,
                report.announcement_id,
                ann_date.isoformat(),
            )
            return {
                "path": None,
                "source": None,
                "fallback_used": False,
                "error": "no exchange match",
            }

        if target.exists() or target.is_symlink():
            return {
                "path": None,
                "source": None,
                "fallback_used": False,
                "error": "existing file requires review",
            }
        # Step 3: download the candidate URL.
        ok, err, size = provider.download_candidate(url, str(target))
        if not ok:
            logger.info(
                "fallback: exchange download failed for %s url=%s err=%s",
                report.ts_code,
                url,
                err,
            )
            return {
                "path": None,
                "source": None,
                "fallback_used": False,
                "error": f"exchange download failed: {err}",
            }

        source_label = "sse" if report.ts_code.endswith(".SH") else "szse"
        report.adjunct_url = url
        report.file_path = str(target)
        report.file_size = size
        report.source = source_label
        if not report.extracted_text:
            report.extraction_status = "downloaded"
        try:
            self.db.add(report)
            self.db.commit()
        except Exception:  # pragma: no cover - defensive
            self.db.rollback()
            return {
                "path": None,
                "source": None,
                "fallback_used": False,
                "error": "DB commit failed",
            }

        logger.info(
            "fallback: downloaded via %s for %s ann=%s url=%s size=%s",
            source_label,
            report.ts_code,
            report.announcement_id,
            url,
            size,
        )
        return {
            "path": target,
            "source": source_label,
            "fallback_used": True,
            "error": None,
        }

    # ------------------------------------------------------------------
    # PDF text extraction
    # ------------------------------------------------------------------

    def extract_text_for_report(self, report_id: int, fmt: str = "md") -> bool:
        """Do not mistake successful parsing for verified visual completeness."""
        report = self.db.get(CninfoReport, report_id)
        if report is None or not report.file_path or report.extracted_text:
            return False
        path = Path(report.file_path)
        if (
            not path.is_file()
            or path.is_symlink()
            or path.stat().st_size > evidence.MAX_PDF
            or not path.resolve().is_relative_to(_DEFAULT_PDF_DIR.resolve())
        ):
            return False
        try:
            parsed = extract_markdown(path) if fmt == "md" else extract_text(path)
            if not parsed or not parsed.strip() or len(parsed) > evidence.MAX_CHARS:
                raise ValueError("empty or oversized text")
            engine = getattr(parsed, "engine", "pymupdf4llm" if fmt == "md" else "plain")
            actual = "md" if engine == "pymupdf4llm" else "text"
            if actual == "md":
                rel = f"{report.stock_code}/{report.announcement_id}.md"
                md = _DEFAULT_MD_DIR / rel
                if not md.resolve().is_relative_to(_DEFAULT_MD_DIR.resolve()):
                    raise ValueError("invalid archive path")
                try:
                    md.parent.mkdir(parents=True, exist_ok=True)
                    if md.is_symlink():
                        raise ValueError("invalid archive file")
                    if not md.exists():
                        with NamedTemporaryFile(dir=md.parent) as tmp:
                            tmp.write(parsed.encode())
                            tmp.flush()
                            os.fsync(tmp.fileno())
                            os.link(tmp.name, md)
                    if md.read_bytes() != parsed.encode():
                        raise ValueError("different markdown already stored")
                    report.md_path = rel
                except OSError:
                    logger.warning("filing_md_unavailable report=%s", report_id)
            report.extracted_text = str(parsed)
            report.extracted_format = actual
            report.extraction_status = "extracted"
            report.extracted_at = datetime.now(UTC)
            evidence.record_index(_DEFAULT_PDF_DIR, report, engine, fmt != actual)
        except Exception as exc:
            logger.warning("filing_parse_failed report=%s reason=%s", report_id, type(exc).__name__)
            if not report.extracted_text:
                report.extraction_status = "failed"
                self.db.commit()
            return False
        self.db.commit()
        return True

    def search_pages(self, report_id, query):
        report = self.db.get(CninfoReport, report_id)
        if report is None:
            return None
        return evidence.search_evidence(_DEFAULT_PDF_DIR, report, query)

    # ------------------------------------------------------------------
    # Query helpers
    # ------------------------------------------------------------------

    def list_reports_for_download(
        self,
        ts_code: str,
        start_date: date,
        report_type: str = "all",
        only_pending: bool = True,
        local_only: bool = False,
    ) -> list[CninfoReport]:
        """Return ORM rows for one ``ts_code`` that need a PDF download.

        Args:
            ts_code: Tushare 证券代码 (e.g. ``600519.SH``).
            start_date: Lower bound on ``announcement_time`` (inclusive).
            report_type: ``annual`` / ``semi`` / ``q1`` / ``q3`` / ``all``.
                Only applied when set to one of the four concrete values.
            only_pending: When ``True`` (default), skip rows that already
                have ``file_path`` set — used for idempotent re-runs.

        Returns:
            ORM rows ordered by ``announcement_time`` desc.
        """
        stmt = select(CninfoReport).where(
            and_(
                CninfoReport.ts_code == ts_code,
                CninfoReport.source == "cninfo",
                CninfoReport.announcement_time >= start_date,
                CninfoReport.adjunct_url.isnot(None),
            )
        )
        if report_type in ("annual", "semi", "q1", "q3"):
            stmt = stmt.where(CninfoReport.adjunct_type == report_type)
        if local_only:
            stmt = stmt.where(
                CninfoReport.file_path.is_not(None),
                CninfoReport.md_path.is_(None),
                CninfoReport.extracted_text.is_(None),
                CninfoReport.extraction_status.in_(["pending", "downloaded"]),
            )
        elif only_pending:
            stmt = stmt.where(
                CninfoReport.file_path.is_(None),
                CninfoReport.extracted_text.is_(None),
                CninfoReport.md_path.is_(None),
                CninfoReport.extraction_status == "pending",
            )
        stmt = stmt.order_by(CninfoReport.announcement_time.desc())

        return list(self.db.execute(stmt).scalars().all())

    def list_reports(
        self,
        ts_code: str | None = None,
        fiscal_year: int | None = None,
        fiscal_quarter: int | None = None,
        adjunct_type: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        has_text: bool | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """Return a paginated list of report rows + meta."""
        if page < 1:
            page = 1
        if page_size < 1 or page_size > 100:
            page_size = 20

        stmt = select(CninfoReport)
        count_stmt = select(func.count(CninfoReport.id))

        if ts_code:
            stmt = stmt.where(CninfoReport.ts_code == ts_code)
            count_stmt = count_stmt.where(CninfoReport.ts_code == ts_code)
        if fiscal_year is not None:
            resolved = year_expression(self.db)
            stmt = stmt.where(resolved == fiscal_year)
            count_stmt = count_stmt.where(resolved == fiscal_year)
        if fiscal_quarter is not None:
            stmt = stmt.where(CninfoReport.fiscal_quarter == fiscal_quarter)
            count_stmt = count_stmt.where(CninfoReport.fiscal_quarter == fiscal_quarter)
        if adjunct_type:
            stmt = stmt.where(CninfoReport.adjunct_type == adjunct_type)
            count_stmt = count_stmt.where(CninfoReport.adjunct_type == adjunct_type)
        if start_date:
            stmt = stmt.where(CninfoReport.announcement_time >= start_date)
            count_stmt = count_stmt.where(CninfoReport.announcement_time >= start_date)
        if end_date:
            stmt = stmt.where(CninfoReport.announcement_time <= end_date)
            count_stmt = count_stmt.where(CninfoReport.announcement_time <= end_date)
        if has_text is True:
            stmt = stmt.where(CninfoReport.extracted_text.isnot(None))
            count_stmt = count_stmt.where(CninfoReport.extracted_text.isnot(None))
        elif has_text is False:
            stmt = stmt.where(CninfoReport.extracted_text.is_(None))
            count_stmt = count_stmt.where(CninfoReport.extracted_text.is_(None))

        stmt = stmt.order_by(CninfoReport.announcement_time.desc())
        stmt = stmt.offset((page - 1) * page_size).limit(page_size)

        rows = self.db.execute(stmt).scalars().all()
        total = self.db.execute(count_stmt).scalar() or 0

        ts_codes = [r.ts_code for r in rows]
        name_map = self._stock_name_map(ts_codes)

        latest = self.db.execute(select(func.max(CninfoReport.updated_at))).scalar()

        return {
            "items": [_to_out(row, name_map=name_map) for row in rows],
            "total": int(total),
            "page": page,
            "page_size": page_size,
            "updated_at": latest.isoformat() if latest else None,
        }

    def _stock_name_map(self, ts_codes: list[str]) -> dict[str, str | None]:
        """Return a mapping of ts_code -> ETFInfo.name for the given codes."""
        if not ts_codes:
            return {}
        rows = self.db.execute(
            select(ETFInfo.code, ETFInfo.name).where(ETFInfo.code.in_(ts_codes))
        ).all()
        return dict(rows)

    def get_report(self, report_id: int) -> dict[str, Any] | None:
        report = self.db.get(CninfoReport, report_id)
        if report is None:
            return None
        name_map = self._stock_name_map([report.ts_code])
        return _to_detail(report, name_map=name_map)

    def get_coverage(self) -> dict[str, Any]:
        """Return aggregate counts for the dashboard."""
        total = self.db.execute(select(func.count(CninfoReport.id))).scalar() or 0

        stocks_covered = (
            self.db.execute(select(func.count(distinct(CninfoReport.ts_code)))).scalar() or 0
        )

        stocks_with_text = (
            self.db.execute(
                select(func.count(distinct(CninfoReport.ts_code))).where(
                    CninfoReport.extracted_text.isnot(None)
                )
            ).scalar()
            or 0
        )

        resolved = year_expression(self.db)
        year_rows = self.db.execute(
            select(
                resolved,
                func.count(CninfoReport.id),
            )
            .group_by(resolved)
        ).all()
        fiscal_year_breakdown = {int(y): int(c) for y, c in year_rows if y is not None}

        adjunct_rows = self.db.execute(
            select(CninfoReport.adjunct_type, func.count(CninfoReport.id)).group_by(
                CninfoReport.adjunct_type
            )
        ).all()
        adjunct_breakdown = {str(t): int(c) for t, c in adjunct_rows if t}

        latest = self.db.execute(select(func.max(CninfoReport.updated_at))).scalar()

        return {
            "total_reports": int(total),
            "stocks_covered": int(stocks_covered),
            "stocks_with_text": int(stocks_with_text),
            "fiscal_year_breakdown": fiscal_year_breakdown,
            "adjunct_type_breakdown": adjunct_breakdown,
            "updated_at": latest.isoformat() if latest else None,
        }

    # ------------------------------------------------------------------
    # Internal: upsert
    # ------------------------------------------------------------------

    def _upsert(
        self,
        record: dict[str, Any],
        ts_code: str,
        stock_code: str,
        org_id: str,
    ) -> int:
        """Upsert a single cninfo announcement into ``cninfo_reports``.

        Idempotent on the unique ``announcement_id`` constraint.  Returns
        1 on success, 0 on failure.
        """
        values = cninfo_values(record, ts_code, stock_code, org_id)
        stmt = pg_insert(CninfoReport).values(**values)
        excluded = stmt.excluded
        stmt = stmt.on_conflict_do_update(
            index_elements=["announcement_id"],
            set_={
                "announcement_title": excluded.announcement_title,
                "adjunct_url": excluded.adjunct_url,
                "fiscal_year": excluded.fiscal_year,
                "updated_at": func.now(),
            },
            where=and_(
                CninfoReport.ts_code == excluded.ts_code,
                CninfoReport.source == "cninfo",
                CninfoReport.adjunct_type == excluded.adjunct_type,
            ),
        )
        try:
            if self.db.execute(stmt.returning(CninfoReport.id)).scalar_one_or_none() is None:
                raise RuntimeError("cninfo: announcement identity conflict")
            self.db.commit()
            return 1
        except Exception:
            # PG aborts the transaction on the first error; without this
            # rollback every subsequent insert is doomed with
            # ``InFailedSqlTransaction``.
            try:
                self.db.rollback()
            except Exception:  # pragma: no cover - defensive
                pass
            raise


# ---------------------------------------------------------------------------
# Serialisation helpers
# ---------------------------------------------------------------------------


def _to_out(report: CninfoReport, name_map: dict[str, str | None] | None = None) -> dict[str, Any]:
    return {
        "id": report.id,
        "ts_code": report.ts_code,
        "stock_name": (name_map or {}).get(report.ts_code),
        "stock_code": report.stock_code,
        "org_id": report.org_id,
        "sec_code": report.sec_code,
        "announcement_id": report.announcement_id,
        "announcement_title": report.announcement_title,
        "adjunct_url": report.adjunct_url,
        "file_path": report.file_path,
        "file_size": report.file_size,
        "announcement_time": (
            report.announcement_time.isoformat() if report.announcement_time else None
        ),
        "adjunct_type": report.adjunct_type,
        "is_periodic": bool(report.is_periodic),
        "registered_year": report.fiscal_year,
        "fiscal_year": period_year(report.announcement_title, report.adjunct_type, report.fiscal_year),
        "fiscal_quarter": report.fiscal_quarter,
        "extraction_status": report.extraction_status,
        "extracted_at": report.extracted_at.isoformat() if report.extracted_at else None,
        "source": report.source,
        "created_at": report.created_at.isoformat() if report.created_at else None,
        "updated_at": report.updated_at.isoformat() if report.updated_at else None,
    }


def _to_detail(
    report: CninfoReport, name_map: dict[str, str | None] | None = None
) -> dict[str, Any]:
    out = _to_out(report, name_map=name_map)
    # raw_payload is stored as TEXT (JSON string); parse for detail view.
    raw = None
    if report.raw_payload:
        import json as _json

        try:
            raw = _json.loads(report.raw_payload)
        except (TypeError, ValueError):
            raw = None
    out["raw_payload"] = raw
    out["evidence"] = evidence.read_evidence(_DEFAULT_PDF_DIR, report)[0]
    out["extracted_text_preview"] = (
        (report.extracted_text or "")[:_PREVIEW_LEN] if report.extracted_text else None
    )
    return out
