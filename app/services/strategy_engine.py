"""Strategy execution engine.

Replaces the hard-coded signal_generator.py with a registry-driven engine
that can run any registered strategy on a single instrument or on a universe
of instruments.
"""

from datetime import UTC, date, datetime
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy.orm import Session

from app.data.crypto_quality import retired
from app.data.indicators.adjusted_prices import adjusted_ohlc
from app.data.repositories import price_repository
from app.models.etf import ETFInfo
from app.services.backtest_market import completed_through, instrument_profile
from app.strategies.base import StrategyRegistry

# Extra calendar days added to the requested lookback when fetching bars,
# to absorb weekends, public holidays, and exchange closures.
LOOKBACK_BUFFER = 30


def _usable_crypto_window(code: str, bars: pd.DataFrame, cutoff: date) -> bool:
    """Check only observable bars. Never roll an invalid close back to an old price."""
    if retired(code, cutoff) or pd.Timestamp(bars["trade_date"].iloc[-1]).date() != cutoff:
        return False
    if bars["is_synthetic"].any():
        return False
    prices = bars[["open", "high", "low", "close", "raw_close"]].to_numpy(dtype=float)
    if not np.isfinite(prices).all() or (prices <= 0).any():
        return False
    opening, high, low, closing, _ = prices.T
    return bool(
        ((low <= np.minimum(opening, closing)) & (high >= np.maximum(opening, closing))).all()
    )


def _fetch_bars(
    db: Session,
    etf_code: str,
    start_date: date,
    end_date: date,
) -> pd.DataFrame:
    """Fetch adjusted daily bars for a single instrument from the local repo."""
    if price_repository.is_before_list_date(db, etf_code, end_date):
        return pd.DataFrame()

    df = price_repository.get_bars(
        db, etf_code, start_date, end_date, adjusted=True, provenance=True
    )
    if df.empty:
        return df

    df = adjusted_ohlc(df)
    df["etf_code"] = etf_code

    numeric_cols = ["open", "high", "low", "close", "volume"]
    for col in numeric_cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    return df.sort_values("trade_date").reset_index(drop=True)


def run_strategy_on_instrument(
    db: Session,
    etf_code: str,
    strategy_type: str,
    params: dict[str, Any],
    trade_date: date,
    lookback_days: int = 120,
    *,
    decision_time: datetime | None = None,
) -> list[dict[str, Any]]:
    """Run a single strategy on a single instrument for the latest bar.

    Returns a list containing zero or one signal dict. The signal dict has
    keys: ``type`` (BUY/SELL/HOLD), ``strength`` (0-100), ``metadata``.

    Use the latest completed bar available at the decision time, including
    the previous session when today's close has not yet been published.
    """
    strategy_class = StrategyRegistry.get(strategy_type)
    if strategy_class is None:
        return []

    strategy = strategy_class(params, db=db)
    min_needed = strategy.bars_needed()

    start = trade_date - pd.Timedelta(days=lookback_days + LOOKBACK_BUFFER)
    df = _fetch_bars(db, etf_code, start, trade_date)

    if df.empty:
        return []
    info = db.get(ETFInfo, etf_code) if db is not None else None
    market, _, _ = instrument_profile(etf_code, info)
    cutoff = completed_through(market, trade_date, decision_time or datetime.now(UTC))
    dates = pd.to_datetime(df["trade_date"]).dt.date
    df = df.loc[dates <= cutoff].reset_index(drop=True)
    if df.empty or len(df) < min_needed:
        return []
    as_of = pd.Timestamp(df["trade_date"].iloc[-1]).date()

    if market == "crypto" and not _usable_crypto_window(etf_code, df, cutoff):
        return []

    result = strategy.generate(df)
    if result is None:
        return []

    metadata = dict(result.metadata or {})
    metadata["as_of_date"] = as_of.isoformat()
    metadata["stale"] = as_of < trade_date

    return [
        {
            "type": result.signal_type,
            "strength": result.strength,
            "metadata": metadata,
        }
    ]


def _fetch_universe_bars(
    db: Session,
    etf_codes: list[str],
    start_date: date,
    end_date: date,
) -> pd.DataFrame:
    """Fetch adjusted daily bars for multiple instruments."""
    df = price_repository.get_bars_for_codes(
        db, etf_codes, start_date, end_date, adjusted=True, provenance=True
    )
    if df.empty:
        return df

    df = adjusted_ohlc(df)

    numeric_cols = ["open", "high", "low", "close", "volume"]
    for col in numeric_cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    return df.sort_values(["etf_code", "trade_date"]).reset_index(drop=True)


def run_strategy_on_universe(
    db: Session,
    etf_codes: list[str],
    strategy_type: str,
    params: dict[str, Any],
    trade_date: date,
    lookback_days: int = 120,
    *,
    decision_time: datetime | None = None,
) -> list[dict[str, Any]]:
    """Run a strategy across a universe of instruments.

    For cross-sectional strategies the strategy's ``generate_universe`` method
    is called with multi-instrument data. For time-series strategies the
    strategy is run per instrument.

    Returns a list of signal dicts. Cross-sectional signals already include
    ``etf_code``; time-series signals have it injected here.
    """
    strategy_class = StrategyRegistry.get(strategy_type)
    if strategy_class is None:
        return []

    strategy = strategy_class(params, db=db)

    now = decision_time or datetime.now(UTC)
    if strategy.family == "cross_sectional" and hasattr(strategy, "generate_universe"):
        start = trade_date - pd.Timedelta(days=lookback_days + LOOKBACK_BUFFER)
        df = _fetch_universe_bars(db, etf_codes, start, trade_date)
        if df.empty:
            return []
        infos = {}
        if db is not None:
            infos = {row.code: row for row in db.query(ETFInfo).filter(ETFInfo.code.in_(etf_codes))}
        markets = {code: instrument_profile(code, infos.get(code))[0] for code in etf_codes}
        cutoffs = {
            code: completed_through(market, trade_date, now) for code, market in markets.items()
        }
        df = df.copy()
        df["trade_date"] = pd.to_datetime(df["trade_date"])
        df = df.loc[df["trade_date"] <= pd.to_datetime(df["etf_code"].map(cutoffs))]
        if df.empty:
            return []
        # Exclude the entire suspect instrument *before* ranking its peers.
        crypto = [code for code, market in markets.items() if market == "crypto"]
        if crypto:
            groups = df.loc[df["etf_code"].isin(crypto)].groupby("etf_code")
            invalid = [
                code
                for code, bars in groups
                if not _usable_crypto_window(code, bars, cutoffs[code])
            ]
            if invalid:
                df = df.loc[~df["etf_code"].isin(invalid)].reset_index(drop=True)
                if df.empty:
                    return []
        latest = df.groupby("etf_code")["trade_date"].max()
        signals = strategy.generate_universe(df, trade_date)
        for signal in signals:
            as_of = latest[signal["etf_code"]].date()
            signal["metadata"] = {
                **(signal.get("metadata") or {}),
                "as_of_date": as_of.isoformat(),
                "stale": as_of < trade_date,
            }
        return signals

    all_signals = []
    for code in etf_codes:
        signals = run_strategy_on_instrument(
            db, code, strategy_type, params, trade_date, lookback_days, decision_time=now
        )
        for sig in signals:
            sig["etf_code"] = code
            all_signals.append(sig)
    return all_signals
