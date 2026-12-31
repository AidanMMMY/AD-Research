"""A-Share Individual Stock Daily ETL Pipeline.

Fetches daily OHLCV bars for all active China A-share individual stocks
and upserts them into the ``instrument_daily_bar`` table.

Uses TushareProvider's daily() endpoint as the data source.

Scheduled at 16:00 daily (after A-share market close at 15:00 CST).
"""

import logging
from datetime import date, timedelta

import pandas as pd
from sqlalchemy import case, func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.cache import cache_invalidate_pattern
from app.data.pipelines.base import ETLPipeline
from app.data.providers.tushare_provider import TushareProvider
from app.models.etf import AdjFactorHistory, ETFInfo, InstrumentDailyBar

logger = logging.getLogger(__name__)


class AStockDailyPipeline(ETLPipeline):
    """ETL pipeline for A-share individual stock daily OHLCV bars."""

    job_name = "a_stock_daily_etl"

    def __init__(self, db: Session, target_date: date | None = None) -> None:
        provider = TushareProvider()
        super().__init__(provider=provider, db=db)
        self.target_date = target_date

    def extract(self) -> pd.DataFrame:
        """Fetch daily bars for active A-share individual stocks.

        Uses the market-wide bulk endpoint (1 API call for all ~5000 stocks)
        when targeting a single date — the scheduler always targets yesterday.

        Falls back to per-stock fetching for date-range requests (legacy).
        """

        # 1. Query active A-share individual stocks from DB (for FK filtering)
        stocks = (
            self.db.query(ETFInfo)
            .filter(ETFInfo.market == "A股")
            .filter(ETFInfo.instrument_type == "STOCK")
            .filter(ETFInfo.status == "active")
            .all()
        )

        if not stocks:
            logger.warning("AStockDailyPipeline: No active A-share stocks found")
            return pd.DataFrame()

        codes = [s.code for s in stocks]
        self._expected_codes = codes
        logger.info("AStockDailyPipeline: Processing %d active A-share stocks", len(codes))

        # 2. Determine target trade date
        # 2026-08-08 循环/断点审计：与 a_share.py 一致——从库内最新交易日
        # 次日续抓（与"昨天"取较小者），断档日自动补数。
        if self.target_date:
            target_date = self.target_date
        else:
            latest = (
                self.db.query(func.max(InstrumentDailyBar.trade_date)).scalar()
            )
            yesterday = date.today() - timedelta(days=1)
            if latest is None:
                target_date = yesterday
            else:
                target_date = min(yesterday, latest + timedelta(days=1))

        self._effective_date = target_date
        # 3. Fetch daily bars — use bulk endpoint for single-date fetches
        #    (1 API call for ~5000 stocks vs 5000 per-stock calls)
        df = self.provider.fetch_daily_all_market(trade_date=target_date)

        if df.empty:
            logger.info(
                "AStockDailyPipeline: No bars returned for %s (market closed?)",
                target_date,
            )
            return df

        # 4. Keep only our registered A-share stocks (filter out B-shares, etc.)
        known_codes = set(codes)
        before = len(df)
        df = df[
            df["etf_code"].isin(known_codes)
            & (pd.to_datetime(df["trade_date"]).dt.date == target_date)
        ].copy()
        logger.info(
            "AStockDailyPipeline: Bulk fetch %d rows → %d after filtering for %s",
            before, len(df), target_date,
        )

        return self._eligible_stock_bars(df)

    def _eligible_stock_bars(self, data: pd.DataFrame) -> pd.DataFrame:
        """Quarantine suspect pairs before validation so ETL reports partial coverage."""
        if data.empty:
            return data
        if "adj_factor" not in data:
            raise ValueError("A-share stock bars require a cumulative adj_factor")
        factors = pd.to_numeric(data["adj_factor"], errors="coerce")
        valid = factors.between(1e-8, 1e10, inclusive="left")
        checked = data.loc[valid].copy()
        checked["adj_factor"] = factors.loc[valid]
        blocked = self._check_adj_factor_continuity(checked)
        if blocked:
            checked = checked.loc[~checked["etf_code"].isin(blocked)].copy()
        rejected = len(data) - len(checked)
        if rejected:
            logger.error("AStockDailyPipeline: withheld %d invalid factor pairs", rejected)
            checked.attrs["rejected_bars"] = rejected + data.attrs.get("rejected_bars", 0)
        checked.attrs["stock_factors_checked"] = True
        return checked

    def load(self, data: pd.DataFrame) -> int:
        """Upsert daily bar records into ``instrument_daily_bar``.

        Uses PostgreSQL ON CONFLICT DO UPDATE for idempotent writes.
        The unique key is (etf_code, trade_date).
        """

        if data.empty:
            return 0
        # Direct callers of load() do not go through extract()/normalize().
        if not data.attrs.get("stock_factors_checked"):
            data = self._eligible_stock_bars(data)
            if data.empty:
                return 0

        all_cols = [
            "etf_code",
            "trade_date",
            "open",
            "high",
            "low",
            "close",
            "volume",
            "amount",
            "pre_close",
            "change_pct",
            "turnover_rate",
            "adj_factor",
        ]
        present_cols = [c for c in all_cols if c in data.columns]

        # Keep every row's key set identical (fill None instead of dropping).
        # Dropping None per row produces heterogeneous multi-row VALUES, which
        # makes SQLAlchemy render the missing column as a per-row bound
        # parameter and breaks ON CONFLICT DO UPDATE at compile time
        # (same production failure as a_share_daily_etl on 2026-07-16).
        records = []
        for _, row in data.iterrows():
            record = {}
            for col in present_cols:
                v = row.get(col)
                if v is None or (isinstance(v, float) and pd.isna(v)) or pd.isna(v):
                    record[col] = None
                else:
                    record[col] = v
            records.append(record)

        if not records:
            return 0

        # Columns that are all NULL are omitted from the DO UPDATE SET so we
        # do not overwrite existing values with NULL.
        cols_with_data = [
            col
            for col in present_cols
            if col not in ("etf_code", "trade_date")
            and any(record.get(col) is not None for record in records)
        ]

        stmt = insert(InstrumentDailyBar).values(records)
        set_clause = {}
        for col in cols_with_data:
            excluded_col = getattr(stmt.excluded, col)
            set_clause[col] = case(
                (excluded_col.is_not(None), excluded_col),
                else_=getattr(InstrumentDailyBar, col),
            )

        stmt = stmt.on_conflict_do_update(
            index_elements=["etf_code", "trade_date"],
            set_=set_clause,
        )

        # Never expose one committed representation without its matching pair.
        try:
            self.db.execute(stmt)
            self._load_adj_factor_history(data)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

        # Invalidate caches that depend on daily bar data
        try:
            cache_invalidate_pattern("indicator:*")
            cache_invalidate_pattern("screen:*")
            cache_invalidate_pattern("etf:list:*")
        except Exception:
            logger.exception("Failed to invalidate caches after A-stock daily ETL")

        return len(records)

    def _check_adj_factor_continuity(self, data: pd.DataFrame) -> set[str]:
        """ERROR-log adj_factor discontinuities against the previous stored bar.

        Quarantine only large downward resets with unchanged previous close
        and continuous raw prices. Upward jumps may be recovery from legacy
        normalization. Other discontinuities remain diagnostic only.
        """
        if data.empty or "adj_factor" not in data.columns:
            return set()
        blocked: set[str] = set()
        try:
            new_bars = [
                (
                    str(row["etf_code"]),
                    row["trade_date"],
                    float(row["adj_factor"]),
                    float(row["close"]) if pd.notna(row.get("close")) else None,
                    float(row["pre_close"]) if pd.notna(row.get("pre_close")) else None,
                )
                for _, row in data.iterrows()
                if pd.notna(row.get("adj_factor")) and float(row["adj_factor"]) > 0
            ]
            if not new_bars:
                return set()

            codes = [bar[0] for bar in new_bars]
            cutoff = min(bar[1] for bar in new_bars)
            prev_dates = (
                self.db.query(
                    InstrumentDailyBar.etf_code,
                    func.max(InstrumentDailyBar.trade_date).label("prev_date"),
                )
                .filter(InstrumentDailyBar.etf_code.in_(codes))
                .filter(InstrumentDailyBar.trade_date < cutoff)
                .group_by(InstrumentDailyBar.etf_code)
                .subquery()
            )
            prev_rows = (
                self.db.query(
                    InstrumentDailyBar.etf_code,
                    InstrumentDailyBar.adj_factor,
                    InstrumentDailyBar.close,
                )
                .join(
                    prev_dates,
                    (InstrumentDailyBar.etf_code == prev_dates.c.etf_code)
                    & (InstrumentDailyBar.trade_date == prev_dates.c.prev_date),
                )
                .all()
            )
            previous = {
                code: (float(af), float(raw) if raw else None)
                for code, af, raw in prev_rows if af is not None and af > 0
            }

            for code, trade_date, new_af, close, pre_close in new_bars:
                if code not in previous:
                    continue
                prev_af, prev_close = previous[code]
                factor_ratio = new_af / prev_af
                if abs(factor_ratio - 1.0) <= 0.05:
                    continue
                price_ratio = close / prev_close if close is not None and prev_close else None
                # A genuine split/dividend moves the raw price inversely to
                # the factor, so factor_ratio * price_ratio stays ~1.
                if price_ratio and abs(factor_ratio * price_ratio - 1.0) <= 0.05:
                    continue
                if (
                    factor_ratio <= 0.5
                    and prev_close == pre_close
                    and price_ratio is not None
                    and 0.8 <= price_ratio <= 1.2
                ):
                    blocked.add(code)
                logger.error(
                    "AStockDailyPipeline: adj_factor discontinuity for %s on %s: "
                    "prev=%.6f new=%.6f (ratio %.4f) without a matching price gap "
                    "(close/previous raw close = %s) — possible baseline seam, check the "
                    "adj_factor source before trusting adjusted returns",
                    code,
                    trade_date,
                    prev_af,
                    new_af,
                    factor_ratio,
                    f"{price_ratio:.4f}" if price_ratio else "N/A",
                )
        except Exception:
            logger.exception("AStockDailyPipeline: adj_factor continuity check failed")
            raise
        return blocked

    def _load_adj_factor_history(self, data: pd.DataFrame) -> int:
        """Upsert target-date adj_factor rows into ``adj_factor_history``."""
        if data.empty or "adj_factor" not in data.columns:
            return 0

        records = []
        for _, row in data.iterrows():
            af = row.get("adj_factor")
            if af is None or pd.isna(af):
                continue
            records.append(
                {
                    "etf_code": row.get("etf_code"),
                    "trade_date": row.get("trade_date"),
                    "adj_factor": float(af),
                    "source": "tushare",
                }
            )

        if not records:
            return 0

        stmt = (
            insert(AdjFactorHistory)
            .values(records)
            .on_conflict_do_update(
                index_elements=["etf_code", "trade_date"],
                set_={
                    "adj_factor": insert(AdjFactorHistory).excluded.adj_factor,
                    "source": insert(AdjFactorHistory).excluded.source,
                    "updated_at": func.now(),
                },
            )
        )
        self.db.execute(stmt)
        logger.info(
            "AStockDailyPipeline: staged %d rows into adj_factor_history",
            len(records),
        )
        return len(records)
