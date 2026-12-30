"""Research-report ETL pipeline.

Fetches recent analyst research reports for active A-share stocks from
Eastmoney (via akshare) and upserts them into the ``research_reports``
table. The actual fetch + upsert logic lives in
:class:`ResearchReportService`; this pipeline is a thin orchestrator
that wires the service into the standard ``ETLPipeline`` contract
(extract -> transform -> load) so it shows up in the ETL log table and
the same retry semantics apply.

Scheduled daily at 18:00 Asia/Shanghai (after both A-share and US
market data has been ingested for the day).

Incrementality:
  * ``extract()`` fetches a rotating window of the active A-share
    universe (day-of-year rotation inside the service), so
    consecutive runs converge on full coverage.
  * Re-runs are idempotent thanks to the unique constraint on
    ``(ts_code, title, publish_date)``, so a too-wide window is safe.
"""

from __future__ import annotations

import logging
import os
from typing import Any

from sqlalchemy.orm import Session

from app.core.redis_client import get_redis_client
from app.data.pipelines.base import ETLPipeline, ETLResult
from app.data.pipelines.sellside_recent import PAUSE, defer_source
from app.data.providers.eastmoney_research_provider import EastMoneyResearchProvider
from app.data.providers.sellside_directory import supplement
from app.services.research_report_service import ResearchReportService

logger = logging.getLogger(__name__)


class ResearchReportsPipeline(ETLPipeline):
    """Pipeline that refreshes ``research_reports`` daily."""

    job_name = "research_reports_daily"

    def __init__(self, db: Session) -> None:
        provider = EastMoneyResearchProvider()
        super().__init__(provider=provider, db=db)
        self.service = ResearchReportService(db, provider=provider)

    def run(self) -> ETLResult:
        """Run the pipeline.

        Skips the base-class OHLCV validation/normalization since the
        payload is structured analyst reports, not price bars.
        """
        result = ETLResult()
        self._create_log()
        try:
            guard = get_redis_client() if os.getenv("SELLSIDE_RECENT_ENABLED") == "1" else None
            if guard and guard.exists(PAUSE):
                result.error = result.defer_retry = "source_cooldown"
                self._update_log(status="skipped", error=result.error)
                return result
            self.provider.last_batch = {}
            records = self.extract()
            if guard and self.provider.last_batch.get("stopped_http"):
                defer_source(guard, self.provider.retry_after)
            upserts = self.transform(records)
            written = self.load(upserts)
            extra = supplement(self.db)
            written += extra.get("inserted", 0)
            result.records = written
            if extra["status"] not in {"success", "disabled", "already_attempted", "not_due"}:
                result.warnings.append("supplemental directory: " + extra["status"])
            if self.service.conflict_count:
                result.warnings.append("incompatible report keys withheld")
            stats = self.provider.last_batch
            if self._log is not None:
                self._log.extra_data = {
                    "symbols": stats, "raw_rows": len(records),
                    "withheld": self.service.conflict_count, "report_rc": extra,
                }
            # Do not retry an entire batch of up to 198 source lookups.
            if not written and stats.get("failed") and stats["failed"] == stats["attempted"]:
                result.error = result.defer_retry = "all_attempted_symbols_failed"
                self._update_log(status="failed", records=written, error=result.error)
                return result
            result.success = True
            if stats.get("failed"):
                result.warnings.append("incomplete research report collection")
            self._update_log(status="partial" if result.warnings else "success", records=written)
            logger.info(
                "ResearchReportsPipeline: Upserted %d research reports (raw=%d)",
                written,
                len(records),
            )
        except Exception as exc:
            error_msg = str(exc)
            result.success = False
            result.error = error_msg
            self._update_log(status="failed", error=error_msg)
            logger.error("ResearchReportsPipeline failed: %s", error_msg)
        return result

    # ----- ETL stages -----------------------------------------------------

    def extract(self) -> list[dict[str, Any]]:
        """Fetch a small batch of recent reports from the provider.

        Returns the raw normalized records straight from the provider
        (fetch-only — persistence happens in :meth:`load`).  The
        service rotates through the active A-share universe by
        day-of-year, so consecutive daily runs converge on full
        coverage and re-runs stay idempotent via the unique
        constraint.
        """
        return self.service.fetch_recent_report_rows(limit=198)

    def transform(self, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Identity transform — service already normalized the rows.

        Kept as a stage so the pipeline contract is explicit and so
        tests have a clean place to hook a mock.
        """
        return list(records)

    def load(self, records: list[dict[str, Any]]) -> int:
        """Upsert via the service.

        Empty input is a no-op (returns 0); this keeps the daily
        scheduler green when there are no new reports.
        """
        if not records:
            return 0
        return self.service._upsert(records)
