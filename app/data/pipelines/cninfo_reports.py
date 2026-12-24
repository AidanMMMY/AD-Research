"""Cninfo periodic report ETL pipeline.

Daily job that fetches periodic reports over a rolling window
from cninfo for the configured A-share universe and upserts the
metadata into ``cninfo_reports``.  PDF download + text extraction are
performed out-of-band by the API endpoints.

The base :class:`ETLPipeline` contract expects DataFrame-shaped
``extract``/``load`` methods, but cninfo returns a small list of dicts —
we override ``run`` entirely (mirroring ``ListingEventsPipeline``) and
re-use the parent's ``run_with_retry`` for the backoff logic.
"""

import logging
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.data.pipelines.base import ETLPipeline, ETLResult
from app.data.providers.base import DataProvider
from app.services.cninfo_report_service import CninfoReportService

logger = logging.getLogger(__name__)


class _CninfoProviderAdapter(DataProvider):
    """Minimal :class:`DataProvider` adapter used only so the base class
    ``ETLLog`` row can store a non-empty ``source``.  We do not actually
    call any of the abstract methods on it."""

    @property
    def name(self) -> str:
        return "cninfo"

    def fetch_etf_list(self):  # pragma: no cover - unused
        return []

    def fetch_daily_bars(self, codes, start_date, end_date):  # pragma: no cover - unused
        import pandas as pd

        return pd.DataFrame()

    def fetch_realtime_quotes(self, codes):  # pragma: no cover - unused
        import pandas as pd

        return pd.DataFrame()

    def get_market_hours(self, code=None):  # pragma: no cover - unused
        from app.data.providers.base import MarketHours

        return MarketHours()


class CninfoReportsPipeline(ETLPipeline):
    """ETL pipeline that refreshes ``cninfo_reports`` daily.

    Scheduled at 17:00 Asia/Shanghai (after A-share market close) so we
    catch the same-day annual / semi-annual reports that often land just
    after-hours.
    """

    job_name = "cninfo_reports_daily"

    def __init__(
        self,
        db,
        *,
        service: CninfoReportService | None = None,
        window_days: int = 7,
    ) -> None:
        provider = _CninfoProviderAdapter()
        super().__init__(provider=provider, db=db)
        self.service = service or CninfoReportService(db)
        if window_days < 0:
            raise ValueError("window_days must be nonnegative")
        self.window_days = window_days
        today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
        self._window = (today - timedelta(days=window_days), today)

    # ------------------------------------------------------------------
    # Override the default run() — we don't need normalize / validate
    # for this non-OHLCV dataset, and ``run_with_retry`` still works
    # because it delegates to run().
    # ------------------------------------------------------------------

    def run(self) -> ETLResult:
        result = ETLResult()
        self._create_log()

        today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
        start = today - timedelta(days=self.window_days)
        self._window = (start, today)
        try:
            written = self.load(self.transform(self.extract()))
            counts = getattr(self.service, "market_scan_counts", {})
            expected = counts.get("expected") if isinstance(counts, dict) else None
            if expected is not None and expected != written:
                raise RuntimeError(f"cninfo: wrote {written} of {expected} matching reports")
            if written <= 0 and expected != 0:
                raise RuntimeError("cninfo: unverified empty scan")
            result.records = written
            result.success = True
            result.quality = "complete" if written else "no_matching_reports"
            if not written:
                result.warnings.append("Verified scan found no matching reports")
            status = "success" if written else "skipped"
        except Exception as exc:
            self.db.rollback()
            result.error = (
                str(exc)
                if isinstance(exc, (RuntimeError, ValueError)) and str(exc).startswith("cninfo")
                else f"cninfo scan failed: {type(exc).__name__}"
            )
            result.quality = "scan_failed"
            status = "failed"
            logger.error("CninfoReportsPipeline failed: %s", result.error)

        counts = getattr(self.service, "market_scan_counts", {})
        counts = counts if isinstance(counts, dict) else {}
        result.records = counts.get("actual", result.records)
        self._log.extra_data = {
            "date": today.isoformat(),
            "window_start": start.isoformat(),
            "source": self.provider.name,
            "quality": result.quality,
            "scanned": counts.get("scanned"),
            "expected": counts.get("expected"),
            "actual": result.records,
        }
        self._update_log(status=status, records=result.records, error=result.error)
        return result

    # ------------------------------------------------------------------
    # extract / transform / load
    # ------------------------------------------------------------------

    def extract(self) -> list[dict[str, Any]]:
        """One paginated market scan per report category, not per stock."""
        start, today = self._window
        written = self.service.refresh_market_reports(start, today)
        return [{"_synthetic_count": written}]

    def transform(self, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """No-op — extraction already returned ORM-ready dicts."""
        return records

    def load(self, records: list[dict[str, Any]]) -> int:
        """No-op — the service writes rows inside ``extract``.

        We return the count carried over so the parent ``run`` can
        populate the ETL log.
        """
        if not records:
            return 0
        return int(records[0].get("_synthetic_count", 0))
