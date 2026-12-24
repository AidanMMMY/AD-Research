"""Repair missing A-share ETF closes with a dated cross-sectional feed."""

import logging
import math
from datetime import date

import pandas as pd
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.cache import cache_invalidate_pattern
from app.core.calendar import previous_trading_day
from app.data.pipelines.base import ETLPipeline
from app.data.providers.tushare_provider import TushareProvider
from app.models.etf import ETFInfo, InstrumentDailyBar

logger = logging.getLogger(__name__)


def _dated(frame, day, codes):
    if frame is None or frame.empty:
        raise ValueError("ETF snapshot missing")
    result = frame.loc[
        frame["ts_code"].isin(codes) & (frame["trade_date"].astype(str) == day.strftime("%Y%m%d"))
    ].copy()
    if result["ts_code"].duplicated().any():
        raise ValueError("Ambiguous ETF snapshot")
    return result.set_index("ts_code")


def close_rows(raw, factors, prior_factors, day, prior_day, codes, previous):
    """Keep the prior stored factor basis. Tushare reports lots and thousand yuan."""
    prices = _dated(raw, day, codes)
    now = _dated(factors, day, codes)["adj_factor"].to_dict()
    prior = _dated(prior_factors, prior_day, codes)["adj_factor"].to_dict()
    result = []
    for code, row in prices.iterrows():
        if code not in now:
            continue
        factor = float(now[code])
        if code in previous:
            before = float(prior.get(code, 0))
            if not math.isfinite(before) or before <= 0:
                continue
            factor = float(previous[code]) * factor / before
        elif code in prior:
            # Missing local prior close: don't splice an absolute vendor factor into history.
            continue
        # The first trading day may lack a prior factor.
        record = {k: float(row[k]) for k in ("open", "high", "low", "close", "pre_close")}
        record.update(
            adj_factor=factor,
            volume=float(row["vol"]) * 100,
            amount=float(row["amount"]) * 1000,
            change_pct=float(row["pct_chg"]),
        )
        if (
            not all(math.isfinite(x) for x in record.values())
            or min(record[k] for k in ("low", "pre_close", "adj_factor")) <= 0
        ):
            continue
        if (
            record["amount"] < 0
            or record["volume"] < 0
            or not all(record["low"] <= record[k] <= record["high"] for k in ("open", "close"))
        ):
            continue
        record["volume"] = round(record["volume"])
        result.append({**record, "trade_date": day, "etf_code": code})
    return pd.DataFrame(result)


class ETFClosingRepair(ETLPipeline):
    job_name = "etf_close_repair"

    def __init__(self, db: Session, day: date):
        super().__init__(provider=TushareProvider(), db=db)
        self.target_date = self._effective_date = day

    def extract(self):
        day = self.target_date
        prev = previous_trading_day(day)
        if not prev:
            raise ValueError("No preceding session")
        bar = InstrumentDailyBar
        active = set(
            self.db.scalars(
                select(ETFInfo.code).where(
                    ETFInfo.market == "A股",
                    ETFInfo.status == "active",
                    ETFInfo.instrument_type == "ETF",
                )
            )
        )
        present = set(
            self.db.scalars(
                select(bar.etf_code).where(bar.trade_date == day, bar.etf_code.in_(active))
            )
        )
        codes = active - present
        self._expected_codes = sorted(codes)
        if not codes:
            return pd.DataFrame()
        previous = dict(
            self.db.execute(
                select(bar.etf_code, bar.adj_factor).where(
                    bar.trade_date == prev, bar.etf_code.in_(codes)
                )
            ).all()
        )
        pro = self.provider._pro
        stamp = day.strftime("%Y%m%d")
        return close_rows(
            pro.fund_daily(trade_date=stamp),
            pro.fund_adj(trade_date=stamp),
            pro.fund_adj(trade_date=prev.strftime("%Y%m%d")),
            day,
            prev,
            codes,
            previous,
        )

    def load(self, data):
        if data.empty:
            return 0
        stmt = (
            insert(InstrumentDailyBar)
            .values(data.to_dict("records"))
            .on_conflict_do_nothing(index_elements=["etf_code", "trade_date"])
            .returning(InstrumentDailyBar.etf_code)
        )
        inserted = self.db.scalars(stmt).all()
        self.db.commit()
        try:
            for pattern in ("indicator:*", "screen:*", "etf:list:*"):
                cache_invalidate_pattern(pattern)
        except Exception:
            logger.warning("Cache invalidation failed after ETF repair")
        return len(inserted)
