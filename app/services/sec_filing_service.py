"""SEC EDGAR filing service.

Orchestrates SEC EDGAR → ``sec_filings`` upserts and exposes
listing / detail / metrics helpers for the API layer.

Public methods
--------------
- ``sync_filings_for_ticker(db, ticker) -> int``
    Fetch the full submissions feed for one ticker and upsert every
    10-K / 10-Q / 20-F (no 8-K — see ``sec_edgar_provider``).
- ``sync_all_sp500(db, batch_size=50) -> int``
    Walk the cached SEC ticker directory and upsert filings for each
    ticker with a CIK.  Processes ``batch_size`` tickers per call so
    one run never blocks for hours.
- ``extract_metrics_for_filing(db, accession_number) -> bool``
    Look up the filing row, hit the XBRL companyfacts endpoint and
    persist the extracted metrics + flip ``extraction_status`` to
    ``success`` / ``failed``.
"""

import logging
import math
import re
from collections import Counter
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import String, case, cast, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.data.providers.sec_edgar_provider import SecAccessPaused, SecEdgarProvider
from app.models.etf import ETFInfo
from app.models.sec_filing import SecFiling
from app.services.sec_evidence import filing_evidence

logger = logging.getLogger(__name__)


# These exact pairs were incorrect in the historical hand-maintained directory.
# Keep the rows intact. Other CIKs (including past parents) remain discoverable.
_REJECTED_PAIRS = (("PEP", "0000077360"), ("LOW", "0000060672"), ("TXN", "0000097210"))


def reportable_issuer():
    return tuple_(SecFiling.ticker, SecFiling.cik).not_in(_REJECTED_PAIRS)


# Form types worth ingesting — mirrors ``sec_edgar_provider._TARGET_FORM_TYPES``
# but we re-list here to keep the service decoupled from the provider.
_TARGET_FORMS = {"10-K", "10-Q", "20-F", "20-F/A", "10-K/A", "10-Q/A"}


class SecFilingService:
    """Service for SEC EDGAR filing ingestion + read APIs."""

    def __init__(
        self,
        db: Session,
        provider: SecEdgarProvider | None = None,
    ) -> None:
        self.db = db
        self.provider = provider or SecEdgarProvider()
        self.sync_counts: Counter[str] = Counter()

    # ------------------------------------------------------------------
    # Write path
    # ------------------------------------------------------------------

    def sync_filings_for_ticker(self, ticker: str) -> int:
        """Synchronize one issuer. A missing mapping is not an empty disclosure list."""
        ticker = ticker.upper().strip().removesuffix(".US")
        mapping = self.provider.load_ticker_to_cik_map()
        if not mapping:
            raise RuntimeError("empty SEC directory")
        if ticker not in mapping:
            raise KeyError("unknown ticker")
        return self._sync_issuer(ticker, mapping[ticker])

    def _sync_issuer(self, ticker: str, cik: str) -> int:
        if (ticker, cik) in _REJECTED_PAIRS:
            raise ValueError("rejected issuer mapping")
        payload = self.provider.fetch_submissions(cik)
        if not isinstance(payload, dict) or not isinstance(
            (payload.get("filings") or {}).get("recent"), dict
        ):
            raise ValueError("invalid submissions")
        if payload.get("cik") is not None and str(payload["cik"]).zfill(10) != str(cik).zfill(10):
            raise ValueError("issuer mismatch")
        # The directory and submissions must agree when SEC supplies share symbols.
        if "tickers" in payload:
            symbols = payload["tickers"]
            if not isinstance(symbols, list) or ticker.replace(".", "-") not in {
                v.upper().replace(".", "-") for v in symbols if isinstance(v, str)
            }:
                raise ValueError("issuer ticker mismatch")
        forms = payload["filings"]["recent"].get("form")
        if not isinstance(forms, list):
            raise ValueError("missing form list")
        records = self._parse_recent_filings(payload, cik=cik, ticker=ticker)
        if len(records) != sum(form in _TARGET_FORMS for form in forms):
            raise ValueError("incomplete submissions")
        return self._upsert_records(records)

    def sync_all_sp500(self, batch_size: int = 50) -> int:
        """Weekly rotation over the cached directory, not an index membership claim."""
        self.sync_counts.clear()
        ticker_map = self.provider.load_ticker_to_cik_map()
        if not ticker_map:
            raise RuntimeError("empty SEC directory")
        keys = sorted(ticker_map)
        size = min(len(keys), max(1, int(batch_size)))
        start = (date.today().toordinal() // 7 * size) % len(keys)
        seen = set()
        for ticker in (keys[start:] + keys[:start])[:size]:
            cik = ticker_map[ticker]
            if cik in seen:
                self.sync_counts["aliases"] += 1
                continue
            seen.add(cik)
            self.sync_counts["requested"] += 1
            try:
                self.sync_counts["new"] += self._sync_issuer(ticker, cik)
                self.sync_counts["read"] += 1
            except SecAccessPaused:
                raise
            except Exception as exc:
                self.db.rollback()
                self.sync_counts["failed"] += 1
                logger.warning("SEC submissions failed: %s", type(exc).__name__)
        return self.sync_counts["new"]

    def extract_metrics_for_filing(self, accession_number: str) -> bool:
        if not accession_number:
            return False
        filing = self.db.scalar(select(SecFiling).where(SecFiling.accession_number == accession_number))
        if filing is None or (filing.ticker, filing.cik) in _REJECTED_PAIRS:
            return False
        try:
            facts = self.provider.fetch_company_facts(filing.cik)
            metrics = self.provider.extract_metrics(facts, tickers=[filing.ticker])
        except SecAccessPaused:
            raise
        except Exception as exc:
            logger.warning("SEC Companyfacts unavailable: %s", type(exc).__name__)
            return False
        return self.save_verified_metrics(filing, facts.get("cik"), metrics)

    def save_verified_metrics(self, filing: SecFiling, issuer: Any, observations: list) -> bool:
        """Cross-check each period and accession independently, even within one issuer."""
        if (filing.ticker, filing.cik) in _REJECTED_PAIRS:
            return False
        if not issuer or str(issuer).zfill(10) != str(filing.cik).zfill(10):
            return False
        metrics = [
            {**m, "ticker": filing.ticker, "cik": filing.cik}
            for m in observations
            if filing.report_period
            and (m.get("cik") is None or m.get("cik") == filing.cik)
            and m.get("period_end") == filing.report_period.isoformat()
            and m.get("accession") == filing.accession_number
            and m.get("form") == filing.form_type
            and m.get("filed") == filing.filing_date.isoformat()
            and re.fullmatch(r"[A-Z]{3}", m.get("unit") or "")
            and type(m.get("value")) in (float, int)
            and math.isfinite(m["value"])
        ]
        if not metrics:
            self._mark_extraction_failed(filing, error="no_verified_facts")
            return False
        filing.extracted_metrics = metrics
        filing.extraction_status = "success"
        filing.extracted_at = datetime.now(UTC)
        self.db.commit()
        return True

    # ------------------------------------------------------------------
    # Read path (used by the API)
    # ------------------------------------------------------------------

    def list_filings(
        self,
        page: int = 1,
        page_size: int = 20,
        ticker: str | None = None,
        cik: str | None = None,
        form_type: str | None = None,
        start_date: Any = None,
        end_date: Any = None,
        q: str | None = None,
        sort_by: str = "filing_date",
        sort_dir: str = "desc",
        extraction_status: str | None = None,
    ) -> dict[str, Any]:
        """Return a paginated, filtered list of SEC filings."""
        if page < 1:
            page = 1
        if page_size < 1 or page_size > 100:
            page_size = 20

        sortable = {"filing_date", "report_period", "created_at", "form_type", "ticker"}
        if sort_by not in sortable:
            sort_by = "filing_date"
        sort_dir_norm = sort_dir.lower() if sort_dir.lower() in ("asc", "desc") else "desc"

        stmt = select(SecFiling).where(reportable_issuer())

        if ticker:
            stmt = stmt.where(SecFiling.ticker == ticker.strip().upper().removesuffix(".US"))
        if cik:
            stmt = stmt.where(SecFiling.cik == cik)
        if form_type:
            stmt = stmt.where(SecFiling.form_type == form_type)
        if start_date:
            stmt = stmt.where(SecFiling.filing_date >= start_date)
        if end_date:
            stmt = stmt.where(SecFiling.filing_date <= end_date)
        if q:
            pattern = f"%{q}%"
            stmt = stmt.where(
                (SecFiling.company_name.ilike(pattern)) | (SecFiling.ticker.ilike(pattern))
            )

        effective = case((empty_success(), "pending"), else_=SecFiling.extraction_status)
        counts = {"success": 0, "pending": 0, "failed": 0}
        counts.update(dict(self.db.execute(
            stmt.with_only_columns(effective, func.count(SecFiling.id)).group_by(effective)
        ).all()))
        counts["all"] = sum(counts.values())
        if extraction_status:
            stmt = stmt.where(effective == extraction_status)
        sort_col = getattr(SecFiling, sort_by)
        stmt = stmt.order_by(
            sort_col.desc() if sort_dir_norm == "desc" else sort_col.asc(), SecFiling.id.desc()
        )
        total = counts.get(extraction_status or "all", 0)
        rows = self.db.execute(
            stmt.offset((page - 1) * page_size).limit(page_size)
        ).scalars().all()

        # Filing symbols are bare tickers. Only link a known, matching US stock
        # under the current registrant. Symbol reuse alone is not issuer continuity.
        mapping = SecEdgarProvider.cached_tickers() if rows else {}
        candidates = {
            row.id: f"{row.ticker}.US"
            for row in rows
            if re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", row.ticker)
            and re.fullmatch(r"[0-9]{10}", row.cik)
            and mapping.get(row.ticker) == row.cik
        }
        codes = set()
        if candidates:
            links = select(ETFInfo.code).where(
                ETFInfo.code.in_(set(candidates.values())),
                ETFInfo.market == "US",
                ETFInfo.instrument_type == "STOCK",
            )
            codes.update(self.db.scalars(links))
        verified = {key: code for key, code in candidates.items() if code in codes}
        return {
            "items": [
                {**_to_out(row), "instrument_code": verified.get(row.id)} for row in rows
            ],
            "status_counts": counts,
            "total": int(total),
            "page": page,
            "page_size": page_size,
        }

    def get_filing(self, filing_id: int) -> dict[str, Any] | None:
        """Return one SEC filing detail by id, including extracted metrics."""
        filing = self.db.get(SecFiling, filing_id)
        if filing is None or (filing.ticker, filing.cik) in _REJECTED_PAIRS:
            return None
        return self._detail(filing)

    def get_filing_by_accession(self, accession_number: str) -> dict[str, Any] | None:
        """Return one SEC filing detail by accession number."""
        if not accession_number:
            return None
        stmt = select(SecFiling).where(SecFiling.accession_number == accession_number)
        filing = self.db.execute(stmt).scalar_one_or_none()
        if filing is None or (filing.ticker, filing.cik) in _REJECTED_PAIRS:
            return None
        return self._detail(filing)

    def _detail(self, filing: SecFiling) -> dict[str, Any]:
        payload = _to_detail(filing)
        payload["related_filings"] = []
        if (
            filing.form_type not in _TARGET_FORMS
            or not filing.report_period
            or filing.report_period > filing.filing_date
            or not payload["filing_url"]
        ):
            return payload
        payload.update(filing_evidence(filing))
        base = filing.form_type.removesuffix("/A")
        # These are candidates, not a claim about supersession or intraday order.
        stmt = (
            select(SecFiling)
            .where(
                reportable_issuer(),
                SecFiling.id != filing.id,
                SecFiling.cik == filing.cik,
                SecFiling.report_period == filing.report_period,
                SecFiling.filing_date >= filing.report_period,
                SecFiling.form_type.in_((base, base + "/A")),
            )
            .order_by(SecFiling.filing_date, SecFiling.accession_number)
        )
        payload["related_filings"] = [_to_out(item) for item in self.db.scalars(stmt)]
        return payload

    def get_coverage(self) -> dict[str, Any]:
        """Return coverage stats for the dashboard."""
        # Summarize the same visible population as the paginated list.
        visible = reportable_issuer()
        total, tracked, latest = self.db.execute(
            select(
                func.count(SecFiling.id),
                func.count(func.distinct(SecFiling.ticker)),
                func.max(SecFiling.filing_date),
            ).where(visible)
        ).one()
        by_form = dict(self.db.execute(
            select(SecFiling.form_type, func.count(SecFiling.id))
            .where(visible).group_by(SecFiling.form_type)
        ).all())
        status_counts = dict(self.db.execute(
            select(SecFiling.extraction_status, func.count(SecFiling.id))
            .where(visible).group_by(SecFiling.extraction_status)
        ).all())
        empty = self.db.scalar(
            select(func.count()).select_from(SecFiling).where(visible, empty_success())
        ) or 0
        return {
            "total_filings": int(total),
            "tracked_tickers": int(tracked),
            "by_form_type": by_form,
            "latest_filing_date": latest,
            "extractions_completed": int(status_counts.get("success", 0))-empty,
            "extractions_failed": int(status_counts.get("failed", 0)),
            "extractions_pending": int(status_counts.get("pending", 0))+empty,
        }

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_recent_filings(
        payload: dict[str, Any], *, cik: str, ticker: str
    ) -> list[dict[str, Any]]:
        """Map the SEC ``submissions`` JSON to upsert rows.

        The SEC submissions payload nests the most-recent ~1000 filings
        under ``filings.recent``.  Older archives live under
        ``filings.files`` — we ignore those because the recent window
        covers everything we'd ever refresh weekly.
        """
        if not isinstance(payload, dict):
            return []

        filings = payload.get("filings") or {}
        recent = filings.get("recent") or {}
        if not isinstance(recent, dict):
            return []

        # SEC ships parallel arrays — one entry per filing.
        forms = recent.get("form") or []
        filing_dates = recent.get("filingDate") or []
        report_dates = recent.get("reportDate") or []
        accession_numbers = recent.get("accessionNumber") or []
        primary_documents = recent.get("primaryDocument") or []

        company_name = payload.get("name") or ""

        records: list[dict[str, Any]] = []
        n = len(forms)
        for i in range(n):
            try:
                form = forms[i]
                filing_date_raw = filing_dates[i]
                accession = accession_numbers[i]
            except (IndexError, TypeError):
                continue
            if form not in _TARGET_FORMS:
                continue
            if not accession or not filing_date_raw:
                continue

            primary_doc = primary_documents[i] if i < len(primary_documents) else None
            report_date_raw = report_dates[i] if i < len(report_dates) else None

            filing_date = _coerce_date(filing_date_raw)
            report_date = _coerce_date(report_date_raw) if report_date_raw else None
            if filing_date is None:
                continue

            filing_url = filing_index(cik, str(accession))
            if not filing_url:
                continue

            records.append(
                {
                    "cik": cik,
                    "ticker": ticker,
                    "company_name": company_name or None,
                    "form_type": form,
                    "filing_date": filing_date,
                    "report_period": report_date,
                    "accession_number": str(accession),
                    "primary_document": primary_doc or None,
                    "filing_url": filing_url,
                    "extraction_status": "pending",
                    "source": "sec_edgar",
                }
            )

        return records

    def _upsert_records(self, records: list[dict[str, Any]]) -> int:
        """Upsert ``records`` into ``sec_filings`` idempotently.

        Uses the dialect-appropriate ``ON CONFLICT`` so tests under
        SQLite exercise the same code path as production Postgres.
        """
        if not records:
            return 0

        unique = {}
        for row in records:
            if (row["ticker"], row["cik"]) in _REJECTED_PAIRS:
                raise ValueError("rejected issuer mapping")
            if unique.setdefault(row["accession_number"], row) != row:
                raise ValueError("conflicting submission")
        dialect = self.db.get_bind().dialect.name
        insert = pg_insert if dialect == "postgresql" else sqlite_insert
        # A reused accession cannot silently move evidence between entities, share
        # classes, forms or periods. Exact repeats are read-only, not new filings.
        current = self.db.execute(select(
            SecFiling.accession_number, SecFiling.cik, SecFiling.form_type,
            SecFiling.filing_date, SecFiling.report_period,
        ).where(SecFiling.accession_number.in_(list(unique))))
        for existing in current:
            item = unique[existing.accession_number]
            if (
                existing.cik != item["cik"]
                or existing.form_type != item["form_type"]
                or existing.filing_date != item["filing_date"]
                or (existing.report_period and item.get("report_period")
                    and existing.report_period != item["report_period"])
            ):
                raise ValueError("submission identity changed")
        stmt = insert(SecFiling).values(list(unique.values())).on_conflict_do_nothing(
            index_elements=["accession_number"]
        ).returning(SecFiling.id)
        added = len(self.db.scalars(stmt).all())
        self.db.commit()
        return added

    def _mark_extraction_failed(self, filing: SecFiling, *, error: str) -> None:
        if filing.extraction_status=="success" and filing.extracted_metrics:
            return
        filing.extraction_status = "failed"
        filing.extracted_at = datetime.now(UTC)
        # Stash the error inside extracted_metrics so the UI can surface it
        # without growing the schema.
        filing.extracted_metrics = {"_error": error[:500]}
        self.db.commit()


# ---------------------------------------------------------------------------
# Serialisers
# ---------------------------------------------------------------------------


def filing_index(cik: str, accession: str) -> str | None:
    # The submitter prefix can be a filing agent, not the reporting entity.
    if not re.fullmatch(r"[0-9]{1,10}", str(cik)) or not int(cik):
        return None
    if not re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", accession or ""):
        return None
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession}-index.html"


def empty_success():
    return (SecFiling.extraction_status=="success") & (
        func.coalesce(cast(SecFiling.extracted_metrics,String),"null").in_(("[]","null","{}"))
    )


def _to_out(filing: SecFiling) -> dict[str, Any]:
    return {
        "id": filing.id,
        "cik": filing.cik,
        "ticker": filing.ticker,
        "company_name": filing.company_name,
        "form_type": filing.form_type,
        "filing_date": filing.filing_date.isoformat() if filing.filing_date else None,
        "report_period": filing.report_period.isoformat() if filing.report_period else None,
        "accession_number": filing.accession_number,
        "primary_document": filing.primary_document,
        "filing_url": filing_index(filing.cik, filing.accession_number),
        "extraction_status": ("pending" if filing.extraction_status=="success" and not filing.extracted_metrics else filing.extraction_status),
        "source": filing.source,
        "extracted_at": filing.extracted_at.isoformat() if filing.extracted_at else None,
        "created_at": filing.created_at.isoformat() if filing.created_at else None,
        "updated_at": filing.updated_at.isoformat() if filing.updated_at else None,
    }


def _to_detail(filing: SecFiling) -> dict[str, Any]:
    payload = _to_out(filing)
    payload["extracted_metrics"] = filing.extracted_metrics
    payload["xbrl_file_path"] = filing.xbrl_file_path
    return payload


def _coerce_date(value: Any) -> date | None:
    """Best-effort conversion of an SEC date string to ``date``.

    SEC returns dates as ISO-8601 ``YYYY-MM-DD`` strings; we accept
    that and also tolerate ``datetime`` instances.  Returns ``None`` on
    any unrecognised input so the caller can drop the row.
    """
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
            try:
                return datetime.strptime(s[:10], fmt).date()
            except (TypeError, ValueError):
                continue
    return None
