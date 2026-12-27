"""Crypto daily ETL pipeline.

Fetches daily OHLCV bars for active cryptocurrency instruments from
Binance and upserts them into the ``instrument_daily_bar`` table.

Scheduled at 08:05 CST (00:05 UTC) daily, immediately after the
UTC-midnight daily candle closes. The container runs in Asia/Shanghai
timezone so the CronTrigger value is 08:05 local time.
"""

import logging
from collections import Counter
from datetime import UTC, date, datetime, timedelta

import pandas as pd
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.cache import cache_invalidate_pattern
from app.core.exceptions import DataProviderError
from app.data.crypto_quality import bar_issue, retired
from app.data.pipelines.base import ETLPipeline
from app.data.providers.binance_provider import _DEFAULT_CRYPTO, BinanceProvider
from app.models.etf import ETFInfo, InstrumentDailyBar

logger = logging.getLogger(__name__)

# Keep the pipeline seed list identical to the provider's curated list so the
# two stay in sync automatically.
_SEED_INSTRUMENTS = _DEFAULT_CRYPTO


class CryptoDailyPipeline(ETLPipeline):
    """ETL pipeline for cryptocurrency daily bars.

    Sources data from Binance and loads it into ``instrument_daily_bar``.
    Reuses the polymorphic ``etf_info`` table (market="CRYPTO") so
    that all downstream indicator / scoring / signal / backtest engines
    work for crypto without schema changes.
    """

    job_name = "crypto_daily_etl"

    def __init__(
        self,
        db: Session,
        target_date: date | None = None,
        seed_instruments: bool = True,
    ) -> None:
        provider = BinanceProvider()
        super().__init__(provider=provider, db=db)
        self.target_date = target_date
        self._seed_on_first_run = seed_instruments
        self._expected_codes: list[str] | None = None

    # ------------------------------------------------------------------
    # Extract
    # ------------------------------------------------------------------

    def _ensure_instruments(self) -> None:
        """Ensure crypto instruments exist in ``etf_info``.

        On first run inserts the curated list of instruments so that
        downstream queries (filtered by market="CRYPTO") return them.
        Subsequent runs are a no-op because of ON CONFLICT DO NOTHING.
        """
        records = [
            {
                "code": code,
                "name": name,
                "market": "CRYPTO",
                "exchange": "BINANCE",
                "category": category,
                "currency": "USDT",
                "instrument_type": "CRYPTO",
                "status": "active",
            }
            for code, name, category in _SEED_INSTRUMENTS
            if not retired(code, datetime.now(UTC).date())
        ]
        # Internal .US codes can collide with equities. Never overwrite an
        # existing instrument's identity, name or category during daily ETL.
        self.db.execute(
            insert(ETFInfo).values(records).on_conflict_do_nothing(index_elements=["code"])
        )
        self.db.commit()

    def extract(self) -> pd.DataFrame:
        """Fetch daily bars for active crypto instruments."""
        if self._seed_on_first_run:
            self._ensure_instruments()

        instruments = (
            self.db.query(ETFInfo)
            .filter(ETFInfo.market == "CRYPTO")
            .filter(ETFInfo.status == "active")
            .all()
        )

        self._expected_codes = [inst.code for inst in instruments]
        if not instruments:
            logger.info("CryptoDailyPipeline: No active crypto instruments found")
            return pd.DataFrame()

        codes = self._expected_codes
        logger.info("CryptoDailyPipeline: Fetching %d crypto instruments", len(codes))

        # Crypto markets are 24/7.  The target date is "yesterday" in UTC
        # because the daily candle closes at 00:00 UTC. Only the target and
        # its immediate predecessor are needed. This is not a backfill.
        target_date = self.target_date or (datetime.now(UTC).date() - timedelta(days=1))
        self._effective_date = target_date
        start_date = target_date - timedelta(days=1)
        end_date = target_date
        requested = [code for code in codes if not retired(code, target_date)]
        df = self.provider.fetch_daily_bars(requested, start_date, end_date)

        if df.empty:
            # Zero rows with active instruments means the feed is broken
            # (geo-block, API outage). Fail loudly so the ETL log records
            # "failed" instead of a fake "success" that masks the outage.
            raise DataProviderError(
                f"Binance returned empty DataFrame for {len(codes)} "
                f"active crypto instruments ({start_date}..{end_date})"
            )

        current = df[df["trade_date"] == target_date].copy()
        if current.empty:
            raise DataProviderError(f"Binance returned no rows for target date {target_date}")

        # A .US suffix alone is not evidence of a requested Binance pair.
        unexpected = ~current["etf_code"].isin(requested)
        if unexpected.any():
            logger.warning(
                "Ignoring unsolicited crypto rows: %s",
                current.loc[unexpected, "etf_code"].tolist()[:10],
            )
        current = current.loc[~unexpected]
        issues = {code: "retired_pair" for code in codes if code not in requested}
        by_code = df.attrs.get("pair_issues", {})
        for code in set(requested) - set(current["etf_code"]):
            issues[code] = by_code.get(code, "target_missing")

        prior = df[df["trade_date"] == start_date]
        prior = prior[~prior.duplicated("etf_code", keep=False)]
        previous = {
            r["etf_code"]: float(r["close"]) for _, r in prior.iterrows() if not bar_issue(r)
        }
        duplicated = current.duplicated("etf_code", keep=False)
        for code in current.loc[duplicated, "etf_code"]:
            issues[code] = "duplicate"
        for _, row in current.loc[~duplicated].iterrows():
            if issue := bar_issue(row):
                issues[row["etf_code"]] = issue

        current = current[~current["etf_code"].isin(issues)].copy()
        current["pre_close"] = current["etf_code"].map(previous)
        change = (pd.to_numeric(current["close"]) / current["pre_close"] - 1) * 100
        current["change_pct"] = change.where(change.abs() <= 9999.9999)
        if issues:
            logger.warning("Crypto daily gaps for %s: %s", target_date, sorted(issues.items())[:25])
        current.attrs["source_stats"] = dict(Counter(issues.values()))
        current.attrs["rejected_bars"] = int(unexpected.sum()) + sum(
            reason in {"duplicate", "invalid_bar", "precision"} for reason in issues.values()
        )
        return current

    def load(self, data: pd.DataFrame) -> int:
        """Upsert daily bar records into ``instrument_daily_bar``.

        Uses PostgreSQL ON CONFLICT DO UPDATE for idempotent writes.
        The unique key is (etf_code, trade_date).
        """
        if data.empty:
            return 0

        records: list[dict] = []
        for _, row in data.iterrows():
            record = {
                "etf_code": row.get("etf_code"),
                "trade_date": row.get("trade_date"),
                "open": row.get("open"),
                "high": row.get("high"),
                "low": row.get("low"),
                "close": row.get("close"),
                "volume": row.get("volume"),
                "amount": row.get("amount"),
                "pre_close": row.get("pre_close"),
                "change_pct": row.get("change_pct"),
                "turnover_rate": row.get("turnover_rate"),
            }
            # PostgreSQL multi-value inserts need identical keys for all rows.
            # A missing prior session must not preserve a stale derived return.
            record = {k: None if pd.isna(v) else v for k, v in record.items()}
            records.append(record)

        if not records:
            return 0

        stmt = (
            insert(InstrumentDailyBar)
            .values(records)
            .on_conflict_do_update(
                index_elements=["etf_code", "trade_date"],
                set_={
                    "open": insert(InstrumentDailyBar).excluded.open,
                    "high": insert(InstrumentDailyBar).excluded.high,
                    "low": insert(InstrumentDailyBar).excluded.low,
                    "close": insert(InstrumentDailyBar).excluded.close,
                    "volume": insert(InstrumentDailyBar).excluded.volume,
                    "amount": insert(InstrumentDailyBar).excluded.amount,
                    "pre_close": insert(InstrumentDailyBar).excluded.pre_close,
                    "change_pct": insert(InstrumentDailyBar).excluded.change_pct,
                },
            )
        )

        self.db.execute(stmt)
        self.db.commit()

        # Invalidate downstream caches
        try:
            cache_invalidate_pattern("indicator:*")
            cache_invalidate_pattern("screen:*")
            cache_invalidate_pattern("etf:list:*")
        except Exception:
            logger.exception("Failed to invalidate caches after crypto daily bar ETL")

        return len(records)
