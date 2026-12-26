"""ETL Pipeline abstract base class.

Provides the standard Extract-Transform-Load flow with logging,
validation, and retry logic for all data ingestion pipelines.
"""

import contextlib
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

import pandas as pd
from sqlalchemy.orm import Session

from app.data.providers.base import DataProvider
from app.data.transformers.normalizer import normalize
from app.data.transformers.validator import validate_all
from app.models.etl import ETLLog

# Map data provider names to the market they represent, used for market-specific
# validation thresholds.
_PROVIDER_MARKET_MAP = {
    "akshare": "A股",
    "tushare": "A股",
    "fmp": "US",
    "yfinance": "US",
    "tiingo": "US",
    "finnhub": "US",
    "binance": "CRYPTO",
}


@dataclass
class ETLResult:
    """Result of an ETL pipeline run."""

    success: bool = False
    records: int = 0
    error: str | None = None
    warnings: list[str] = field(default_factory=list)
    quality: str | None = None
    defer_retry: str | None = None


class ETLPipeline(ABC):
    """Abstract base class for ETL pipelines.

    Subclasses must implement:
      - ``job_name`` property
      - ``extract()`` method
      - ``load()`` method

    The ``run()`` method orchestrates the full ETL flow:
    extract -> normalize -> validate -> load -> post_process.
    """

    def __init__(self, provider: DataProvider, db: Session) -> None:
        self.provider = provider
        self.db = db
        self._log: ETLLog | None = None
        self._expected_codes: list[str] | None = None
        self._effective_date: date | None = None

    @property
    @abstractmethod
    def job_name(self) -> str:
        """Return the unique name of this ETL job."""
        ...

    def _create_log(self) -> ETLLog:
        """Create a new ETLLog record with status 'running'."""
        log = ETLLog(
            job_name=self.job_name,
            source=self.provider.name,
            status="running",
            start_time=datetime.now(UTC),
        )
        self.db.add(log)
        self.db.commit()
        self.db.refresh(log)
        self._log = log
        return log

    def _update_log(
        self,
        status: str,
        records: int = 0,
        error: str | None = None,
    ) -> None:
        """Update the current ETLLog record."""
        if self._log is None:
            return
        self._log.status = status
        self._log.end_time = datetime.now(UTC)
        self._log.records_count = records
        if error:
            self._log.error_msg = error
        self.db.commit()

    @abstractmethod
    def extract(self) -> pd.DataFrame:
        """Extract raw data and return a DataFrame.

        Must be implemented by subclasses.
        """
        ...

    @abstractmethod
    def load(self, data: pd.DataFrame) -> int:
        """Load validated data into the database.

        Must be implemented by subclasses.  Returns the number of
        records written.
        """
        ...

    def post_process(self) -> None:  # noqa: B027
        """Optional post-load hook (e.g. refresh materialized views).

        Subclasses may override this method. It is intentionally a no-op
        rather than abstract because overriding is optional.
        """
        ...

    def run(self) -> ETLResult:
        """Execute the full ETL pipeline.

        Steps:
        1. Create ETLLog (status=running)
        2. extract() raw data
        3. normalize() column names and types
        4. validate_all() four-layer validation
        5. load() into database
        6. post_process()
        7. Update ETLLog (status=success/failed)

        Returns an ETLResult summarising the outcome.
        """
        result = ETLResult()
        self._create_log()

        market = _PROVIDER_MARKET_MAP.get(self.provider.name)
        actual = 0
        rejected_bars = 0
        observations = {}

        def quality(reason: str) -> None:
            result.quality = reason
            target = self._effective_date or getattr(self, "target_date", None)
            self._log.extra_data = {
                "quality": reason,
                "date": target.isoformat() if target else None,
                "source": self.provider.name,
                "expected": (
                    len(set(self._expected_codes)) if self._expected_codes is not None else None
                ),
                "actual": actual,
                "written": result.records,
                **observations,
                **({"defer_retry": result.defer_retry} if result.defer_retry else {}),
                **({"rejected_bars": rejected_bars} if rejected_bars else {}),
            }

        failure = "source_error"
        try:
            # 1. Extract
            raw_df = self.extract()
            observations = {
                key: raw_df.attrs[key]
                for key in ("source_stats", "latest_observed")
                if key in raw_df.attrs
            }
            rejected_bars = int(raw_df.attrs.get("rejected_bars", 0))
            if rejected_bars:
                result.warnings.append(f"Rejected {rejected_bars} invalid daily bars")
            if raw_df.empty:
                target = self._effective_date or getattr(self, "target_date", None)
                closed = False
                if market == "A股" and target:
                    from app.core.calendar import is_trading_day

                    failure = "calendar_unavailable"
                    closed = not is_trading_day(target)
                elif self.job_name == "us_daily_etl" and target:
                    from app.core.us_calendar import is_closed

                    closed = is_closed(target)
                if closed or self._expected_codes == []:
                    reason = "market_closed" if closed else "no_work"
                    quality(reason)
                    result.success = True
                    result.warnings.append(reason)
                    self._update_log(status="skipped", records=0)
                    return result
                result.defer_retry = raw_df.attrs.get("defer_retry")
                failure = "empty_extract"
                raise ValueError(f"{self.provider.name}: empty extract for {target or 'requested range'}")

            # 2. Normalize
            failure = "validation_error"
            normalized_df = normalize(raw_df)
            expected = set(self._expected_codes or [])
            codes = set(normalized_df["etf_code"].dropna())
            actual = len(expected & codes) if expected else len(codes)
            if not actual:
                failure = "no_matching_codes"
                raise ValueError("No matching instruments in extract")

            # 3. Validate
            validation = validate_all(
                normalized_df,
                expected_codes=self._expected_codes,
                market=market,
            )
            result.warnings.extend(validation.warnings)
            if not validation.is_valid:
                raise ValueError(f"Validation failed: {'; '.join(validation.errors)}")

            # 4. Load
            failure = "load_error"
            records = self.load(normalized_df)
            if records <= 0:
                failure = "empty_load"
                raise ValueError("Nonempty extract produced no written rows")
            result.records = records

            # 5. Post-process
            failure = "post_process_error"
            self.post_process()

            # 6. Success
            result.success = True
            partial = bool(expected - codes) or rejected_bars > 0
            quality("incomplete_coverage" if partial else "complete")
            self._update_log(status="partial" if partial else "success", records=records)

        except Exception as exc:
            error_msg = str(exc)
            result.success = False
            result.error = error_msg
            self.db.rollback()
            quality(failure)
            self._update_log(status="failed", records=result.records, error=error_msg)
            # P0-6 (2026-07-16): notify admins on hard failure so a silent
            # crash doesn't go unnoticed until the next morning's
            # freshness check. Imported lazily so the ETL base class
            # stays importable without the notification stack.
            try:
                from app.core.database import SessionLocal
                from app.services.notification_service import NotificationService

                alert_db = SessionLocal()
                try:
                    notifier = NotificationService(alert_db)
                    notifier.send_etl_alert(
                        job_name=self.job_name,
                        error_msg=error_msg,
                    )
                finally:
                    with contextlib.suppress(Exception):
                        alert_db.close()
            except Exception:
                # Never let an alerting failure mask the original error.
                pass

        return result

    def run_with_retry(self, max_attempts: int = 3) -> ETLResult:
        """Run the ETL pipeline with exponential backoff retry.

        Retry delays: 30s, 60s, 120s, ...
        """
        delays = [30 * (2 ** i) for i in range(max_attempts)]

        for attempt in range(max_attempts):
            result = self.run()
            if result.success or result.defer_retry:
                return result

            if attempt < max_attempts - 1:
                sleep_seconds = delays[attempt]
                print(
                    f"[ETL Retry] {self.job_name} attempt {attempt + 1} failed. "
                    f"Retrying in {sleep_seconds}s..."
                )
                time.sleep(sleep_seconds)

        return result
