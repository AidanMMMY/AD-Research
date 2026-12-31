#!/usr/bin/env python3
"""Read-only candidate search. A price ratio is not evidence of a split.

Preserve --dry-run for old callers. Never write guessed whole-series factors.
"""

import argparse
import sys

import pandas as pd
from sqlalchemy import text

from app.core.database import SessionLocal

# Day-over-day price ratio thresholds: screen only, not a split classification.
MIN_RATIO = 0.65  # normally ~1.0; < 0.67 ≈ 2:1 split down
MAX_RATIO = 1.50  # > 1.5 ≈ 2:1 reverse split up


def detect_splits(bars: pd.DataFrame) -> list[dict]:
    """Find possible price discontinuities in chronological bar data.
    Returns list of {index, ratio, date}.
    """
    splits = []
    for i in range(1, len(bars)):
        prev_close = float(bars.iloc[i - 1]["close"])
        curr_close = float(bars.iloc[i]["close"])
        if prev_close <= 0 or curr_close <= 0:
            continue
        ratio = prev_close / curr_close
        if ratio > MAX_RATIO or ratio < MIN_RATIO:
            splits.append(
                {
                    "index": i,
                    "trade_date": bars.iloc[i]["trade_date"],
                    "ratio": ratio,
                    "prev_close": prev_close,
                    "curr_close": curr_close,
                }
            )
    return splits


def main() -> int:
    p = argparse.ArgumentParser(description="Inspect possible ETF breaks (read only)")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--codes", help="Comma-separated ETF codes (default: all)")
    args = p.parse_args()

    if not args.dry_run:
        p.error("Synthetic writes retired. Use --dry-run and verify original disclosures.")
    db = SessionLocal()
    try:
        db.execute(text("SET TRANSACTION READ ONLY"))
        code_filter = ""
        params = {}
        if args.codes:
            code_list = [c.strip() for c in args.codes.split(",")]
            code_filter = "AND e.code = ANY(:codes)"
            params["codes"] = code_list

        etfs = db.execute(
            text(
                f"SELECT code FROM etf_info e WHERE instrument_type='ETF' AND status='active' {code_filter} ORDER BY code"
            ),
            params,
        ).fetchall()
        codes = [r[0] for r in etfs]
        print(f"Found {len(codes)} active ETFs")

        split_etfs = 0

        for code in codes:
            rows = db.execute(
                text(
                    "SELECT trade_date, close FROM instrument_daily_bar WHERE etf_code = :code ORDER BY trade_date"
                ),
                {"code": code},
            ).fetchall()

            if len(rows) < 2:
                continue

            df = pd.DataFrame(rows, columns=["trade_date", "close"])
            splits = detect_splits(df)

            if not splits:
                continue

            split_etfs += 1
            cumulative = 1.0

            for s in splits:
                cumulative *= s["ratio"]
                print(
                    f"  {code} candidate @ {s['trade_date']}: "
                    f"{s['prev_close']:.4f} → {s['curr_close']:.4f} "
                    f"(ratio={s['ratio']:.4f}, cumulative={cumulative:.4f})"
                )

        print(f"Candidate ETFs: {split_etfs}. No changes written.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
