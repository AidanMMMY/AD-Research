"""SEC EDGAR ingestion pipeline.

Refreshes the ``sec_filings`` table for a tracked issuer sample by walking
the cached SEC ticker directory and upserting every 10-K / 10-Q / 20-F
(no 8-K — see ``sec_edgar_provider``) into the table.  After the bulk
ingest, attempts XBRL extraction for any rows still in
``extraction_status='pending'``.

Designed to be invoked from:
  - APScheduler (weekly Saturday 06:00 UTC = ~14:00 Asia/Shanghai)
  - Admin manual refresh API
  - One-shot CLI / test fixtures

The pipeline overrides ``run()`` to bypass the OHLCV validation in the
base class (we are not loading daily price bars) and to keep each
sub-task isolated under its own try/except guard.
"""

import logging
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.data.pipelines.base import ETLPipeline, ETLResult
from app.data.providers.sec_edgar_provider import SecAccessPaused, SecEdgarProvider
from app.models.sec_filing import SecFiling
from app.services.sec_filing_service import SecFilingService, empty_success, reportable_issuer

logger = logging.getLogger(__name__)


class SecEdgarPipeline(ETLPipeline):
    """Pipeline that refreshes the ``sec_filings`` table weekly.

    Sub-tasks (each independently guarded):
      1. ``sync_filings``  — pull submissions for the next batch of
         tracked tickers and upsert new filings.
      2. ``extract_metrics`` — attempt XBRL extraction for pending rows.
    """

    job_name = "sec_edgar_daily"

    def __init__(self, db: Session, batch_size: int = 50) -> None:
        # The base class expects a ``DataProvider``; we don't really use
        # ``self.provider`` so a sentinel is fine.
        provider = SecEdgarProvider()
        super().__init__(provider=provider, db=db)
        self.service = SecFilingService(db=db, provider=provider)
        self.batch_size = max(1, int(batch_size))
        self.extraction: Counter[str] = Counter()

    def run(self) -> ETLResult:
        """Run the two SEC sub-tasks independently."""
        result = ETLResult()
        self._create_log()

        self.extraction.clear()
        paused = False
        for stage, fn in (
            ("submissions", lambda: self.service.sync_all_sp500(batch_size=self.batch_size)),
            ("companyfacts", lambda: self._extract_pending(limit=20)),
        ):
            try:
                fn()
            except SecAccessPaused as exc:
                self.db.rollback()
                result.warnings.append(f"{stage}: SEC HTTP {exc.status}")
                paused = True
                break
            except Exception as exc:
                self.db.rollback()
                result.warnings.append(f"{stage}: {type(exc).__name__}")

        sync = self.service.sync_counts
        facts = self.extraction
        for name, count in (
            ("submissions_failed", sync["failed"]),
            ("facts_deferred", facts["deferred"]),
            ("facts_unverified", facts["unverified"]),
        ):
            if count:
                result.warnings.append(f"{name}: {count}")
        result.records = sync["new"] + facts["verified"]
        if result.warnings:
            result.quality = "partial" if sync["read"] or facts["verified"] else "failed"
            result.defer_retry = "next_scheduled_window"
        else:
            result.quality = "success" if result.records else "skipped"
        result.success = result.quality != "failed"
        reason = "; ".join(result.warnings) or None
        if not result.success:
            result.error = reason
        self._log.extra_data = {
            "submissions": dict(sync), "companyfacts": dict(facts),
            "access_paused": paused, "quality": result.quality,
        }
        self._update_log(status=result.quality, records=result.records, error=reason)
        return result

    # The base class declares extract()/load() as abstract — we override
    # ``run()`` so we don't use them.
    def extract(self):  # pragma: no cover - unused
        raise NotImplementedError("SecEdgarPipeline uses run() override")

    def load(self, data):  # pragma: no cover - unused
        raise NotImplementedError("SecEdgarPipeline uses run() override")

    # ------------------------------------------------------------------
    # Sub-task helpers
    # ------------------------------------------------------------------

    def _extract_pending(self, limit: int = 20) -> int:
        """Attempt XBRL extraction for ``limit`` pending filings.

        Prioritize fresh releases and keep an allocation for older gaps.
        """
        if limit <= 0:
            return 0
        stmt = select(SecFiling.id, SecFiling.cik).where(
            reportable_issuer(), (SecFiling.extraction_status == "pending") | empty_success()
        )
        fresh = max(1, limit - limit // 5)
        rows = list(self.db.execute(
            stmt.order_by(SecFiling.filing_date.desc(), SecFiling.id.desc()).limit(fresh)
        ))
        if len(rows) < limit:
            rows.extend(self.db.execute(
                stmt.where(SecFiling.id.notin_([r.id for r in rows]))
                .order_by(SecFiling.filing_date, SecFiling.id).limit(limit - len(rows))
            ))
        groups: dict[str, list[int]] = {}
        for row in rows:
            groups.setdefault(row.cik, []).append(row.id)
        self.db.rollback()  # No connection held during issuer HTTP calls.
        counts = self.extraction
        counts["selected"] = len(rows)
        for cik, ids in groups.items():
            counts["requested"] += 1
            try:
                observations = self._issuer_facts(cik)
            except SecAccessPaused:
                raise
            except Exception as exc:
                logger.warning("Companyfacts unavailable: %s", type(exc).__name__)
                counts["deferred"] += len(ids)
                continue
            for filing_id in ids:
                try:
                    filing = self.db.get(SecFiling, filing_id)
                    if filing is None or filing.cik != cik or (
                        filing.extraction_status != "pending" and not (
                            filing.extraction_status == "success" and not filing.extracted_metrics
                        )
                    ):
                        counts["changed"] += 1
                        continue
                    saved = self.service.save_verified_metrics(filing, cik, observations)
                    counts["verified" if saved else "unverified"] += 1
                except Exception as exc:
                    counts["deferred"] += 1
                    logger.warning("SEC filing deferred: %s", type(exc).__name__)
                finally:
                    # Individual successful writes have already committed.
                    self.db.rollback()
        return counts["verified"]

    def _issuer_facts(self, cik: str) -> list:
        """Retain only one issuer's parsed observations, never a batch of raw JSON."""
        facts = self.provider.fetch_company_facts(cik)
        if not facts.get("cik") or str(facts["cik"]).zfill(10) != str(cik).zfill(10):
            raise ValueError("issuer mismatch")
        if not isinstance(facts.get("facts"), dict):
            raise ValueError("invalid Companyfacts")
        return self.provider.extract_metrics(facts)
