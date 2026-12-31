"""Reproduce 600519.SH indicators from a fixed read-only projection, offline only.

Run with --query to emit psql input. Pipe its CSV output to this module without
arguments. Nothing in this tool connects to a database or writes data.
"""

import argparse
import json
import sys
from datetime import date

import numpy as np
import pandas as pd

from app.data.adjustment_quality import check_bars
from app.data.indicators.calculator import _INDICATOR_COLUMNS, calculate_single_etf
from app.data.indicators.technical import calc_atr
from app.models.etf import ETFIndicator

CODE = "600519.SH"
FIRST = date(2022, 10, 24)
LAST = date(2025, 1, 2)
CUTOFF = date(2026, 12, 30)
PRICE = [
    "ma5",
    "ma10",
    "ma20",
    "ma60",
    "bb_upper",
    "bb_lower",
    "atr14",
    "macd_dif",
    "macd_dea",
    "macd_hist",
]
RETURN = ["return_1w", "return_1m", "return_3m", "return_6m", "return_1y"]
RISK = ["volatility_20d", "volatility_60d", "max_drawdown_1y"]
METRICS = [*PRICE, "rsi14", *RETURN, *RISK, "sharpe_1y", "amount"]
WINDOWS = {
    "revised": ("2022-10-24", "2025-01-02"),
    "warmup": ("2025-01-03", "2026-03-31"),
    "after_warmup": ("2026-04-01", "2026-11-08"),
    "small_differences": ("2026-11-09", "2026-11-23"),
    "control": ("2026-11-24", "2026-11-24"),
    "late_bars": ("2026-11-25", "2026-12-28"),
    "recent": ("2026-12-29", "2026-12-30"),
}
QUERY = f"""
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout = '4s';
SET LOCAL lock_timeout = '1s';
SET LOCAL max_parallel_workers_per_gather = 0;
COPY (
SELECT b.etf_code,b.trade_date,b.open,b.high,b.low,b.close,b.volume,b.amount,
       b.pre_close,b.adj_factor,b.is_synthetic, h.adj_factor AS history,h.source,
       i.trade_date IS NOT NULL AS stored,
       {", ".join(f"i.{field} AS old_{field}" for field in METRICS)}
FROM instrument_daily_bar b
LEFT JOIN adj_factor_history h ON h.etf_code=b.etf_code AND h.trade_date=b.trade_date
LEFT JOIN etf_indicator i ON i.etf_code=b.etf_code AND i.trade_date=b.trade_date
WHERE b.etf_code='{CODE}' AND b.trade_date BETWEEN '2010-01-01' AND '{CUTOFF}'
ORDER BY b.trade_date
) TO STDOUT WITH CSV HEADER;
ROLLBACK;
"""


def validate(frame):
    if set(METRICS) != set(_INDICATOR_COLUMNS):
        raise ValueError("Review indicator schema")
    days = frame.trade_date
    if not days.is_unique or not days.is_monotonic_increasing or not frame.etf_code.eq(CODE).all():
        raise ValueError("Ambiguous code or date")
    if (
        len(days) != 4116
        or days.iloc[0] != date(2010, 1, 4)
        or days.iloc[-1] != CUTOFF
        or not frame.is_synthetic.eq(False).all()
    ):
        raise ValueError("Snapshot scope changed")
    prices = frame[["open", "high", "low", "close", "adj_factor"]]
    if not np.isfinite(prices).all().all() or prices.le(0).any().any():
        raise ValueError("Invalid bar or factor")
    changed = frame[days.between(FIRST, LAST)]
    if (
        len(changed) != 535
        or changed.trade_date.iloc[0] != FIRST
        or changed.trade_date.iloc[-1] != LAST
        or not changed.source.eq("tushare:180db831d670").all()
        or not changed.history.eq(changed.adj_factor).all()
    ):
        raise ValueError("Repaired dates no longer agree with referenced factor batch")
    check_bars(frame.itertuples(index=False))


def replay(frame):
    """Return both fixed-end and rolling-end price scales for this revised vintage."""
    inputs = frame[["trade_date", "open", "high", "low", "close", "volume", "amount", "adj_factor"]]
    calculated = calculate_single_etf(CODE, inputs)
    if not calculated.trade_date.equals(frame.trade_date):
        raise ValueError("Unexpected calculator calendar")
    fixed = calculated[METRICS].copy()
    rolling = fixed.copy()
    # These ten price-valued indicators are homogeneous under positive scaling.
    # The other columns are dimensionless or unadjusted. Do not scale them.
    rolling[PRICE] = fixed[PRICE].mul(frame.adj_factor.iloc[-1] / frame.adj_factor, axis=0)
    return fixed, rolling


def differences(a, b):
    # Half a database unit and rounding slack, excluding nulls on either side.
    scale = pd.Series({key: ETFIndicator.__table__.c[key].type.scale for key in METRICS})
    tolerance = 0.5 * 10.0 ** (-scale) + 1e-9
    return (a - b).abs().gt(tolerance, axis=1) & a.notna() & b.notna()


def legacy_control(frame, fixed, old, start, end, anchor):
    """Forensic negative control only. Never feed this output to signal generation."""
    sample = frame.trade_date.between(start, end) & frame.stored
    basis = frame.loc[frame.trade_date == anchor, "adj_factor"].item()
    candidate = fixed.copy()
    candidate[PRICE] *= frame.adj_factor.iloc[-1] / basis
    corrected_atr = candidate.atr14.copy()
    shift = (corrected_atr[sample] - old.atr14[sample]).abs().dropna()
    worst = shift.idxmax() if not shift.empty else None
    # 256b44ca^ used unscaled highs/lows against an adjusted previous close.
    candidate["atr14"] = calc_atr(frame.high, frame.low, frame.close * frame.adj_factor / basis)
    mismatch = differences(old, candidate) | (old.isna() != candidate.isna())
    return {
        "anchor": str(anchor),
        "factor": float(basis),
        "stored": int(sample.sum()),
        "mixed_atr_matches": int((sample & ~mismatch.atr14 & old.atr14.notna()).sum()),
        "all_fields_match": int((sample & ~mismatch.any(axis=1)).sum()),
        "atr_change_gt_one_yuan": int((shift > 1).sum()),
        "largest_atr_change_at_same_anchor": (
            None
            if worst is None
            else {
                "trade_date": str(frame.trade_date.at[worst]),
                "stored": float(old.atr14.at[worst]),
                "corrected": round(float(corrected_atr.at[worst]), 4),
            }
        ),
    }


def analyze(frame):
    validate(frame)
    fixed, rolling = replay(frame)
    old = frame[["old_" + key for key in METRICS]].copy()
    old.columns = METRICS
    diff = differences(old, rolling)
    anchored = differences(old, fixed)
    report = {}
    for label, (start, end) in WINDOWS.items():
        dates = frame.trade_date.between(date.fromisoformat(start), date.fromisoformat(end))
        stored = dates & frame.stored
        changed = diff.loc[stored]
        report[label] = {
            "bars": int(dates.sum()),
            "stored": int(stored.sum()),
            "null_disagreement_cells": int(
                (old[stored].isna() != rolling[stored].isna()).sum().sum()
            ),
            "any_difference": int(changed.any(axis=1).sum()),
            "return_or_risk_eight": int(changed[RETURN + RISK].any(axis=1).sum()),
            "rolling_anchor_price": int(changed[PRICE].any(axis=1).sum()),
            "fixed_anchor_price": int(anchored.loc[stored, PRICE].any(axis=1).sum()),
            "difference_days": {k: int(v) for k, v in changed.sum().items() if v},
        }
    checks = {}
    for day in (FIRST, LAST, date(2026, 3, 31), date(2026, 11, 24), CUTOFF):
        sample = frame[frame.trade_date <= day].tail(300).reset_index(drop=True)
        if len(sample) != 300 or sample.trade_date.iloc[-1] != day:
            raise ValueError("Absent cross-check anchor")
        independent = replay(sample)[0].tail(1).reset_index(drop=True)
        current = rolling[frame.trade_date == day].reset_index(drop=True)
        if independent.isna().any().any() or current.isna().any().any():
            raise ValueError("Incomplete anchor")
        checks[day.isoformat()] = [
            k for k, v in differences(independent, current).iloc[0].items() if v
        ]
    return {
        "windows": report,
        "trailing_300_vs_rolling_anchor": checks,
        "legacy_mixed_basis_negative_controls": [
            legacy_control(
                frame, fixed, old, date(2026, 4, 1), date(2026, 6, 25), date(2026, 6, 26)
            ),
            legacy_control(
                frame, fixed, old, date(2026, 6, 26), date(2026, 11, 8), date(2026, 6, 26)
            ),
            legacy_control(
                frame, fixed, old, date(2026, 11, 24), date(2026, 11, 24), date(2026, 11, 24)
            ),
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--query", action="store_true")
    options = parser.parse_args()
    if options.query:
        print(QUERY)
    else:
        bars = pd.read_csv(sys.stdin, true_values=["t"], false_values=["f"], nrows=4117)
        bars["trade_date"] = bars.trade_date.map(date.fromisoformat)
        print(json.dumps(analyze(bars)))
