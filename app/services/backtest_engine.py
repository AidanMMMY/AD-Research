"""Backtest engine core.

Simulates trading based on strategy signals and calculates performance metrics.

Supports configurable execution price models and friction regimes so that
the engine can be calibrated per market:
  - ``execution_price_model="open"`` (default): fills at the adjusted OPEN
    of the bar AFTER the signal bar — the signal computed from bar i's
    close is executed at bar i+1's open. This avoids look-ahead bias:
    a signal derived from a close can never fill at an earlier open.
  - ``execution_price_model="close"``: legacy behaviour using adj_close
    on the signal bar. BASELINE ONLY — known to introduce look-ahead
    bias. Kept for rollback / baseline comparison.
  - ``execution_price_model="next_open"``: event-driven style — fills at
    the NEXT session's adjusted OPEN. Most conservative.

All fill prices use the split/dividend-adjusted price basis (raw price
scaled by ``adj_close / close``) so entries, exits and the NAV
mark-to-market share a single adjusted quote convention.

Friction model:
  - ``market="cn_a"`` (default): A-share standard rates — stamp duty on
    sell side only, commission + transfer fee both sides, with a ¥5
    minimum commission.
  - any other market: legacy symmetric commission + slippage.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import numpy as np
import pandas as pd

from app.data.adjustment_quality import AdjustmentDiscontinuity
from app.data.indicators.adjusted_prices import adjusted_ohlc
from app.data.repositories import price_repository
from app.models.etf import ETFInfo
from app.services.backtest_market import instrument_profile
from app.strategies.base import StrategyRegistry

# ---------------------------------------------------------------------------
# China A-share friction constants (standard retail rates, mid-2024).
# ---------------------------------------------------------------------------
STAMP_TAX_SELL = 0.0005    # 印花税：单边卖出 0.05%
COMMISSION_RATE = 0.001    # 佣金：双边 0.1%
TRANSFER_FEE = 0.00001     # 过户费：双边 0.001%
COMMISSION_MIN = 5.0       # 最低佣金 ¥5

VALID_EXECUTION_MODELS = {"open", "close", "next_open"}
VALID_MARKETS = {"cn_a", "us", "hk", "jp", "crypto", "other"}

# ---------------------------------------------------------------------------
# Market-specific annualization factors (quant P0-4)
# A-share=244, US=252, crypto=365, HK=247. Stocks trade ~244-252 days/yr
# depending on holidays; crypto is 24/7 (365). Crypto also trades
# weekends, so we keep that separate from the equity buckets.
# ---------------------------------------------------------------------------
ANNUALIZATION_FACTORS: dict[str, int] = {
    "cn_a": 244,
    "us": 252,
    "hk": 247,
    "jp": 252,
    "crypto": 365,
    "other": 252,  # legacy default — same as US convention
}


def annualization_factor_for(market: str) -> int:
    """Return the per-market annualization factor used by Sharpe/Sortino.

    Defaults to 252 for unknown markets so legacy callers don't break.
    """
    return ANNUALIZATION_FACTORS.get(market, 252)


def _load_bars(etf_code: str, start_date: date, end_date: date, db: Any) -> pd.DataFrame:
    """Load historical bars for backtesting from the local price repository."""
    if db is None:
        raise ValueError("Backtest engine requires a database session")

    # Guard against backtest ranges that pre-date the instrument's listing
    # or post-date its delisting.
    list_date = price_repository.get_list_date(db, etf_code)
    delist_date = price_repository.get_delist_date(db, etf_code)

    # If the instrument was already delisted before the backtest window
    # starts, there is nothing to trade — exclude it. Windows that overlap
    # the instrument's listed lifetime are allowed and clamped to
    # [list_date, delist_date] below.
    if delist_date and start_date > delist_date:
        return pd.DataFrame()

    if list_date and end_date < list_date:
        return pd.DataFrame()

    # Clamp date range to [list_date, delist_date].
    if list_date and start_date < list_date:
        start_date = list_date
    if delist_date and end_date > delist_date:
        end_date = delist_date

    df = price_repository.get_bars(
        db, etf_code, start_date, end_date, adjusted=True
    )
    if df.empty:
        return df

    # Ensure expected columns are present for the engine.
    df = df[["trade_date", "open", "high", "low", "close", "adj_close", "volume"]].copy()
    return df


class Trade:
    """Represents a single trade."""

    def __init__(
        self,
        entry_date: date,
        exit_date: date | None = None,
        entry_price: float = 0,
        exit_price: float = 0,
        side: str = "long",
        pnl: float = 0,
        pnl_pct: float = 0,
    ):
        self.entry_date = entry_date
        self.exit_date = exit_date
        self.entry_price = entry_price
        self.raw_entry_price = entry_price
        self.raw_exit_price = exit_price
        self.exit_price = exit_price
        self.side = side
        self.pnl = pnl
        self.pnl_pct = pnl_pct


class BacktestResult:
    """Container for backtest results."""

    # Sentinel value stored in metrics["error"] when the engine could not
    # load any price data. Distinguishes "no data available" from a clean
    # run with zero trades (where trade_count == 0 but no error key).
    NO_DATA_ERROR = "no_data"

    def __init__(self):
        self.daily_nav: list[dict[str, Any]] = []
        self.trades: list[Trade] = []
        self.metrics: dict[str, Any] = {}
        self.signals: list[dict[str, Any]] = []
        # Cross-sectional-only breakdown (set when ``run_backtest`` was
        # driven in cross-sectional mode via ``etf_codes``). ``None``
        # for single-instrument runs.
        self.per_symbol: list[dict[str, Any]] | None = None


def get_strategy_signals(
    data: pd.DataFrame,
    strategy_type: str,
    params: dict[str, Any],
) -> pd.Series:
    """Generate trading signals for backtesting using the strategy registry.

    Returns a pandas Series with values:
      1 = BUY, -1 = SELL, 0 = HOLD
    """
    strategy_class = StrategyRegistry.get(strategy_type)
    if strategy_class is None:
        return pd.Series(0, index=data.index)

    strategy = strategy_class(params)
    return strategy.generate_series(data)


# ---------------------------------------------------------------------------
# Friction helpers
# ---------------------------------------------------------------------------


def apply_cn_friction(
    notional: Decimal,
    action: str,
    commission_min: float = COMMISSION_MIN,
    *,
    commission_rate: float = COMMISSION_RATE,
    slippage_rate: float = 0.0,
    instrument_type: str = "STOCK",
) -> Decimal:
    """Compute A-share friction cost for a given notional and side.

    Buy:  commission + transfer fee
    Sell: commission + transfer fee + stamp tax (sell-side only)

    A ¥5 minimum commission is applied per fill.
    """
    if action not in {"buy", "sell"}:
        raise ValueError(f"Unknown action: {action!r}")

    commission = max(notional * Decimal(str(commission_rate)), Decimal(str(commission_min)))
    other_rate = Decimal(str(slippage_rate))
    if instrument_type != "ETF":
        other_rate += Decimal(str(TRANSFER_FEE))
        if action == "sell":
            other_rate += Decimal(str(STAMP_TAX_SELL))
    return commission + notional * other_rate


def _calculate_transaction_cost(
    notional: float,
    commission_rate: float,
    slippage_rate: float,
    action: str = "buy",
    market: str = "other",
    commission_min: float = COMMISSION_MIN,
    instrument_type: str = "STOCK",
) -> float:
    """Return the absolute transaction cost charged on a notional trade.

    For ``market="cn_a"`` the A-share friction model applies (stamp tax
    only on sell, transfer fee both sides, ¥5 minimum commission).
    Otherwise the legacy symmetric commission + slippage model is used.
    """
    if market == "cn_a":
        return float(apply_cn_friction(
            Decimal(str(notional)), action, commission_min,
            commission_rate=commission_rate, slippage_rate=slippage_rate,
            instrument_type=instrument_type,
        ))

    total_cost_rate = commission_rate + slippage_rate
    return notional * total_cost_rate


# ---------------------------------------------------------------------------
# Execution price selection
# ---------------------------------------------------------------------------


def _adjusted_open(df: pd.DataFrame, i: int) -> float:
    """Return bar ``i``'s OPEN on the adjusted price basis.

    The raw open is scaled by the bar's adjustment ratio
    (``adj_close / close``) so fill prices share the same
    split/dividend-adjusted convention as the NAV mark-to-market and
    the end-of-data forced liquidation (both use ``adj_close``).
    """
    row = df.iloc[i]
    close = float(row["close"])
    if close == 0:
        # Degenerate bar — fall back to the raw open rather than divide
        # by zero.
        return float(row["open"])
    return float(row["open"]) * float(row["adj_close"]) / close


def _execution_price(
    df: pd.DataFrame,
    i: int,
    model: str,
) -> float:
    """Return the fill price for a signal at index ``i`` under ``model``.

    Args:
        df: Bars DataFrame sorted by trade_date, with columns
            ``open``, ``close`` and ``adj_close``.
        i: Index of the bar where the (possibly shifted) signal fires.
        model: One of ``"open"``, ``"close"``, ``"next_open"``.

    Notes:
        - ``"open"`` uses the ADJUSTED open of the current bar. The
          caller (``_simulate``) shifts the raw signal series by one bar
          for this model, so the fill at bar ``i``'s open executes the
          signal computed from bar ``i-1``'s close — no look-ahead.
        - ``"close"`` uses the signal bar's ADJ_CLOSE. BASELINE ONLY:
          this is a look-ahead bias and is kept only for rollback.
        - ``"next_open"`` uses the NEXT session's ADJUSTED open. The
          cleanest for event-driven strategies.
    """
    if model not in VALID_EXECUTION_MODELS:
        raise ValueError(
            f"Unknown execution_price_model {model!r}; "
            f"expected one of {sorted(VALID_EXECUTION_MODELS)}"
        )

    if model == "close":
        return float(df.iloc[i]["adj_close"])

    if model == "open":
        return _adjusted_open(df, i)

    # model == "next_open"
    if i + 1 < len(df):
        return _adjusted_open(df, i + 1)
    # No next bar — fall back to last available price (end-of-data).
    return float(df.iloc[i]["adj_close"])


# ---------------------------------------------------------------------------
# Simulation core
# ---------------------------------------------------------------------------


def _simulate(
    df: pd.DataFrame,
    signals: pd.Series,
    *,
    initial_capital: float,
    commission_rate: float,
    slippage_rate: float,
    position_size: float,
    holding_period: int,
    execution_price_model: str,
    market: str,
    apply_friction: bool,
    risk_free_rate: float = 0.02,
    instrument_type: str = "STOCK",
) -> BacktestResult:
    """Execute fills first, then mark the remaining position at the close."""
    result = BacktestResult()
    # Both open models execute yesterday's decision on today's bar. A
    # final-bar signal without a next session cannot generate a new fill.
    fill_model = execution_price_model
    if execution_price_model in {"open", "next_open"}:
        signals = signals.shift(1).fillna(0).astype(int)
        fill_model = "open"

    capital = initial_capital
    position = 0.0
    entry_cost = 0.0
    entry_index = 0
    days_in_market = 0
    gross_pnl = 0.0
    current_trade: Trade | None = None

    for i, (_, row) in enumerate(df.iterrows()):
        trade_date = row["trade_date"]
        price = _execution_price(df, i, fill_model)
        raw_price = float(row["close"] if fill_model == "close" else row["open"])
        signal = int(signals.iloc[i])
        mtm_price = float(row["adj_close"])
        if not np.isfinite(mtm_price) or mtm_price <= 0:
            raise ValueError(f"Invalid closing price on {trade_date}")
        tradable = np.isfinite(price) and price > 0

        if current_trade is None and signal == 1 and tradable and capital > 0:
            # Solve budget = notional + fees, including the commission floor.
            budget = capital * position_size
            notional = budget
            if apply_friction:
                extra = slippage_rate
                if market == "cn_a" and instrument_type != "ETF":
                    extra += TRANSFER_FEE
                notional = budget / (1 + commission_rate + extra)
                if market == "cn_a":
                    notional = min(notional, (budget - COMMISSION_MIN) / (1 + extra))
            if notional > 0:
                entry_cost = budget
                position = notional / price
                capital -= entry_cost
                entry_index = i
                current_trade = Trade(entry_date=trade_date, entry_price=price)
                current_trade.raw_entry_price = raw_price
                result.signals.append({
                    "date": trade_date.isoformat(),
                    "type": "BUY",
                    "raw_price": raw_price,
                    "price": price,
                    "signal_strength": abs(signal),
                    "shares": position,
                    "cost": entry_cost,
                    "fee": entry_cost - notional,
                })

        if current_trade is not None:
            days_in_market += 1

        scheduled_exit = tradable and i > entry_index and (
            signal == -1 or i - entry_index >= holding_period
        )
        if current_trade is not None and (scheduled_exit or i == len(df) - 1):
            exit_price = price if scheduled_exit else mtm_price
            notional = position * exit_price
            fee = 0.0
            if apply_friction:
                fee = _calculate_transaction_cost(
                    notional, commission_rate, slippage_rate, action="sell",
                    market=market, instrument_type=instrument_type,
                )
            proceeds = notional - fee
            capital += proceeds
            current_trade.exit_date = trade_date
            current_trade.exit_price = exit_price
            current_trade.raw_exit_price = raw_price if scheduled_exit else float(row["close"])
            gross_pnl += position * (exit_price - current_trade.entry_price)
            current_trade.pnl = proceeds - entry_cost
            current_trade.pnl_pct = current_trade.pnl / entry_cost
            result.trades.append(current_trade)
            result.signals.append({
                "date": trade_date.isoformat(),
                "type": "SELL",
                "raw_price": current_trade.raw_exit_price,
                "price": exit_price,
                "shares": position,
                "fee": fee,
                "forced": not scheduled_exit,
                "pnl": current_trade.pnl,
                "pnl_pct": current_trade.pnl_pct,
            })
            position = 0.0
            current_trade = None

        result.daily_nav.append({
            "date": trade_date.isoformat(),
            "nav": capital + position * mtm_price,
            "cash": capital,
            "shares": position,
            "price": mtm_price,
            "raw_close": float(row["close"]),
            "signal": signal,
        })

    # Calculate metrics
    final_nav = result.daily_nav[-1]["nav"] if result.daily_nav else initial_capital
    total_return = (final_nav - initial_capital) / initial_capital

    # Daily returns for risk metrics
    nav_series = pd.Series([initial_capital] + [d["nav"] for d in result.daily_nav])
    daily_returns = nav_series.pct_change().dropna()

    # Max drawdown
    cummax = nav_series.cummax()
    drawdown = (nav_series - cummax) / cummax
    max_drawdown = drawdown.min()
    max_drawdown_pct = (
        round(float(max_drawdown) * 100, 2) if not np.isnan(max_drawdown) else 0.0
    )

    # Market-specific annualization (quant P0-4). Defaults to 252 for
    # legacy/other markets so existing dashboards keep working.
    annualization = annualization_factor_for(market)

    # Annualized mean return
    annual_return = (
        float(daily_returns.mean() * annualization)
        if len(daily_returns) > 1
        else 0.0
    )

    # Sharpe ratio (annualized, market-aware)
    if len(daily_returns) > 1 and daily_returns.std() > 0:
        annual_vol = float(daily_returns.std() * np.sqrt(annualization))
        sharpe = (annual_return - risk_free_rate) / annual_vol if annual_vol > 0 else 0.0
    else:
        annual_vol = 0.0
        sharpe = 0.0

    # --- New risk metrics (quant P0-9) ---

    # Sortino: like Sharpe, but only penalises downside volatility.
    # downside_deviation = sqrt(mean(min(r - target, 0)^2)); we use
    # MAR = 0 (target daily return of 0) as is standard for absolute-return
    # strategies.
    sortino: float | None = None
    if len(daily_returns) > 1:
        downside = daily_returns[ daily_returns < 0 ]
        if len(downside) > 0:
            downside_dev = float(np.sqrt((downside ** 2).mean()))
            if downside_dev > 0:
                sortino = (annual_return - risk_free_rate) / (
                    downside_dev * np.sqrt(annualization)
                )

    # Calmar: annualized return / |max drawdown|. None when MDD == 0
    # (cannot divide by zero / no drawdown to compare against).
    calmar: float | None = None
    if max_drawdown < 0:
        calmar = annual_return / abs(float(max_drawdown))

    # VaR / CVaR at 95% confidence. Both expressed as positive losses
    # (i.e. the typical 1-day 95% loss). We return None when the
    # observation count is too small to be meaningful.
    var_95: float | None = None
    cvar_95: float | None = None
    if len(daily_returns) >= 20:
        var_95 = float(-np.percentile(daily_returns, 5))
        tail = daily_returns[daily_returns <= -var_95]
        if len(tail) > 0:
            cvar_95 = float(-tail.mean())

    # Max drawdown duration: longest streak (in trading days) from
    # a peak to a full recovery. A drawdown that is still in progress
    # counts the bars since the last peak. None when not computable.
    max_dd_duration: int | None = _max_drawdown_duration(nav_series)

    # Win rate
    if result.trades:
        wins = sum(1 for t in result.trades if t.pnl_pct > 0)
        win_rate = wins / len(result.trades)
        avg_win = sum(t.pnl_pct for t in result.trades if t.pnl_pct > 0) / wins if wins > 0 else 0
        avg_loss = sum(t.pnl_pct for t in result.trades if t.pnl_pct <= 0) / (len(result.trades) - wins) if len(result.trades) > wins else 0
    else:
        win_rate = 0
        avg_win = 0
        avg_loss = 0

    # Trading days count — use the market-specific annualization factor
    # when computing ``years`` so the geometric annualisation lines up
    # with the Sharpe/Sortino scaling.
    trading_days = len(df)
    years = trading_days / annualization if trading_days > 0 else 1
    annualized_return = (1 + total_return) ** (1 / years) - 1 if years > 0 and total_return > -1 else total_return

    result.metrics = {
        # Backward-compatible keys (must remain present for legacy callers)
        "initial_capital": initial_capital,
        "final_nav": round(final_nav, 2),
        "total_return": round(total_return * 100, 2),
        "annualized_return": round(annualized_return * 100, 2),
        "max_drawdown": max_drawdown_pct,
        "sharpe_ratio": round(sharpe, 2),
        "win_rate": round(win_rate * 100, 2),
        "trade_count": len(result.trades),
        "avg_win": round(avg_win * 100, 2),
        "avg_loss": round(avg_loss * 100, 2),
        "trading_days": trading_days,
        "commission_rate": commission_rate,
        "slippage_rate": slippage_rate,
        "position_size": position_size,
        "risk_free_rate": risk_free_rate,
        "execution_price_model": execution_price_model,
        "market": market,
        "instrument_type": instrument_type,
        "total_fees": sum(s["fee"] for s in result.signals),
        "gross_trading_pnl": gross_pnl,
        "days_in_market": days_in_market,
        "benchmark_return": (
            (float(df["adj_close"].iloc[-1]) / float(df["adj_close"].iloc[0]) - 1) * 100
            if not df.empty else None
        ),
        "apply_friction": apply_friction,
        # New metrics (quant P0-9). None means "not computable", NOT 0.
        "sortino_ratio": (
            round(sortino, 2) if sortino is not None else None
        ),
        "calmar_ratio": (
            round(calmar, 2) if calmar is not None else None
        ),
        "var_95": round(var_95 * 100, 2) if var_95 is not None else None,
        "cvar_95": round(cvar_95 * 100, 2) if cvar_95 is not None else None,
        "max_drawdown_duration": max_dd_duration,
        "annualization_factor": annualization,
    }

    return result


def _max_drawdown_duration(nav_series: pd.Series) -> int | None:
    """Longest underwater period (in trading bars) for ``nav_series``.

    An underwater period starts at a new equity peak and ends the first
    day the NAV reaches a new peak >= the prior peak. A drawdown that
    is still in progress at the end of the series counts the bars
    since the last peak.

    Returns ``None`` if the series is too short to compute.
    """
    if len(nav_series) < 2:
        return None
    cummax = nav_series.cummax()
    underwater = nav_series < cummax
    if not underwater.any():
        return 0

    max_streak = 0
    cur_streak = 0
    for is_under in underwater:
        if is_under:
            cur_streak += 1
            max_streak = max(max_streak, cur_streak)
        else:
            cur_streak = 0
    return int(max_streak)


def risk_free_rate_default() -> float:
    """Default risk-free rate used when callers don't supply one."""
    return 0.02


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def run_backtest(
    etf_code: str,
    strategy_type: str,
    params: dict[str, Any],
    start_date: date,
    end_date: date,
    initial_capital: float = 100000.0,
    commission_rate: float = 0.001,
    slippage_rate: float = 0.001,
    position_size: float = 1.0,
    risk_free_rate: float = 0.02,
    db: Any | None = None,
    execution_price_model: str = "open",
    market: str | None = None,
    apply_friction: bool = True,
    *,
    etf_codes: list[str] | None = None,
) -> BacktestResult:
    """Run a backtest for a single ETF or a cross-sectional universe.

    Two modes:

    1. **Single-instrument** (``etf_code`` is a non-empty string): the
       historical behaviour — load one symbol's bars, generate signals
       with the strategy, run ``_simulate`` in a single pass. The
       ``_simulate`` path is preserved exactly so the single-code
       contract is fully backward-compatible.
    2. **Cross-sectional** (``etf_codes`` is a non-empty list): load
       bars for every code in the universe, run ``_simulate`` per
       symbol, then aggregate per-symbol NAVs into a single portfolio
       NAV with **equal initial capital per symbol**. Per-symbol ``BacktestResult``s are exposed under
       ``result.per_symbol`` (list[dict]) and the combined portfolio
       metrics+trades+signals live at the top level.

    Args:
        etf_code: ETF code to backtest (single-instrument mode).
        strategy_type: Type of strategy (momentum/mean_reversion/rsi).
        params: Strategy parameters.
        start_date: Backtest start date.
        end_date: Backtest end date.
        initial_capital: Starting capital (single instrument) or total
            capital divided across the universe (cross-sectional).
        commission_rate: Per-trade commission rate (single side).
        slippage_rate: Per-trade slippage rate (single side).
        position_size: Position size ratio (0.0 - 1.0).
        risk_free_rate: Annual risk-free rate used in Sharpe calculation.
        db: Optional SQLAlchemy session. If provided, reads adjusted bars
            from instrument_daily_bar; otherwise falls back to AkshareProvider.
        execution_price_model: ``"open"`` (default — fills at the NEXT
            bar's adjusted OPEN, executing the signal from the prior
            bar's close; look-ahead safe), ``"close"`` (BASELINE —
            adj_close, has look-ahead bias), or ``"next_open"`` (next
            session adjusted OPEN).
        market: Optional explicit market override. Defaults to instrument metadata.
        apply_friction: When True (default), apply commission /
            stamp tax / transfer fees per ``market`` rules.
        etf_codes: When provided, run a cross-sectional backtest across
            the universe. Takes precedence over ``etf_code`` when both
            are supplied.

    Returns:
        BacktestResult with NAV, trades, metrics, and signals. For
        cross-sectional runs, ``result.per_symbol`` carries the
        per-symbol breakdown.
    """
    if execution_price_model not in VALID_EXECUTION_MODELS:
        raise ValueError(
            f"Unknown execution_price_model {execution_price_model!r}; "
            f"expected one of {sorted(VALID_EXECUTION_MODELS)}"
        )
    if market is not None and market not in VALID_MARKETS:
        raise ValueError(
            f"Unknown market {market!r}; "
            f"expected one of {sorted(VALID_MARKETS)}"
        )

    # --- Cross-sectional mode --------------------------------------------------
    if etf_codes:
        return _run_backtest_cross_sectional(
            etf_codes=etf_codes,
            strategy_type=strategy_type,
            params=params,
            start_date=start_date,
            end_date=end_date,
            initial_capital=initial_capital,
            commission_rate=commission_rate,
            slippage_rate=slippage_rate,
            position_size=position_size,
            risk_free_rate=risk_free_rate,
            db=db,
            execution_price_model=execution_price_model,
            market=market,
            apply_friction=apply_friction,
        )

    # --- Single-instrument mode (legacy) --------------------------------------
    result = BacktestResult()

    # Clamp position size to a sensible range
    position_size = max(0.0, min(1.0, position_size))

    # Fetch historical data
    try:
        df = _load_bars(etf_code, start_date, end_date, db)
    except AdjustmentDiscontinuity:
        raise
    except Exception:
        # Structured "no data" result — callers can distinguish this from
        # a clean backtest that simply produced zero trades by checking
        # for metrics["error"] == BacktestResult.NO_DATA_ERROR.
        result.metrics = {"error": BacktestResult.NO_DATA_ERROR}
        return result

    if df.empty:
        # Structured "no data" result — callers can distinguish this from
        # a clean backtest that simply produced zero trades by checking
        # for metrics["error"] == BacktestResult.NO_DATA_ERROR.
        result.metrics = {"error": BacktestResult.NO_DATA_ERROR}
        return result

    df = df.sort_values("trade_date").reset_index(drop=True)
    df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.date

    # Generate signals using split/dividend adjusted close
    info = db.get(ETFInfo, etf_code) if db is not None else None
    inferred_market, instrument_type, currency = instrument_profile(etf_code, info)
    market = market or inferred_market
    signal_df = adjusted_ohlc(df)
    signals = get_strategy_signals(signal_df, strategy_type, params)

    result = _simulate(
        df,
        signals,
        initial_capital=initial_capital,
        commission_rate=commission_rate,
        slippage_rate=slippage_rate,
        position_size=position_size,
        holding_period=params.get("holding_period", 20),
        execution_price_model=execution_price_model,
        market=market,
        apply_friction=apply_friction,
        risk_free_rate=risk_free_rate,
        instrument_type=instrument_type,
    )
    result.metrics["currency"] = currency
    result.metrics["base_currency"] = currency
    return result


# ---------------------------------------------------------------------------
# Cross-sectional backtest (quant P1)
# ---------------------------------------------------------------------------


def _run_backtest_cross_sectional(
    *,
    etf_codes: list[str],
    strategy_type: str,
    params: dict[str, Any],
    start_date: date | None,
    end_date: date | None,
    initial_capital: float,
    commission_rate: float,
    slippage_rate: float,
    position_size: float,
    risk_free_rate: float,
    db: Any | None,
    execution_price_model: str,
    market: str | None,
    apply_friction: bool,
) -> BacktestResult:
    """Run a multi-symbol backtest with equal starting allocations.

    Mechanics:
        1. Run ``_simulate`` independently for each symbol with a 1/N
           share of the total capital.
        2. Combine the per-symbol NAV series into a single portfolio
           NAV by summing them each bar.
        3. Recompute the top-level metrics from the combined NAV.
        4. Per-symbol ``BacktestResult``s are kept under
           ``result.per_symbol`` for diagnostics.

    Each symbol trades independently. No daily rebalancing occurs.
    """
    if start_date is None or end_date is None:
        raise ValueError(
            "Cross-sectional backtest requires start_date and end_date"
        )

    codes = list(dict.fromkeys(c.strip() for c in etf_codes if c.strip()))
    if not codes:
        empty = BacktestResult()
        empty.metrics = {"error": BacktestResult.NO_DATA_ERROR}
        empty.per_symbol = []
        return empty

    n_symbols = len(codes)
    per_symbol_capital = initial_capital / n_symbols

    per_symbol_results: list[dict[str, Any]] = []
    nav_by_symbol: dict[str, dict[str, float]] = {}
    # Per-symbol trade counts and error tracking.
    trade_total = 0

    for code in codes:
        try:
            sub = run_backtest(
                etf_code=code,
                strategy_type=strategy_type,
                params=params,
                start_date=start_date,
                end_date=end_date,
                initial_capital=per_symbol_capital,
                commission_rate=commission_rate,
                slippage_rate=slippage_rate,
                position_size=position_size,
                risk_free_rate=risk_free_rate,
                db=db,
                execution_price_model=execution_price_model,
                market=market,
                apply_friction=apply_friction,
            )
        except AdjustmentDiscontinuity:
            raise
        except Exception as exc:  # noqa: BLE001 — one bad symbol shouldn't tank the run
            per_symbol_results.append({"etf_code": code, "error": str(exc)})
            continue

        metrics = sub.metrics or {}
        if "error" in metrics or not sub.daily_nav:
            per_symbol_results.append({
                "etf_code": code,
                "error": metrics.get("error", "empty_nav"),
                "trade_count": 0,
            })
            continue

        nav_series = {row["date"]: float(row["nav"]) for row in sub.daily_nav}
        nav_by_symbol[code] = nav_series
        trade_total += len(sub.trades or [])
        per_symbol_results.append({
            "etf_code": code,
            "metrics": metrics,
            "trade_count": len(sub.trades or []),
            "final_nav": round(float(sub.daily_nav[-1]["nav"]) if sub.daily_nav else per_symbol_capital, 2),
        })

    if not nav_by_symbol:
        empty = BacktestResult()
        empty.metrics = {
            "error": BacktestResult.NO_DATA_ERROR,
            "mode": "cross_sectional",
            "universe_size": n_symbols,
            "failed_codes": codes,
        }
        empty.per_symbol = per_symbol_results
        return empty

    # Build the combined NAV by date-aligned summation.
    all_dates = sorted({d for nav in nav_by_symbol.values() for d in nav})
    combined_nav: list[dict[str, Any]] = []
    last_nav: dict[str, float] = {}
    for d in all_dates:
        carried = []
        uninvested = []
        for code in codes:
            values = nav_by_symbol.get(code, {})
            if d in values:
                last_nav[code] = values[d]
            elif code in last_nav:
                carried.append(code)
            else:
                uninvested.append(code)
        combined_nav.append({
            "date": d,
            "nav": sum(last_nav.values()) + len(uninvested) * per_symbol_capital,
            "carried_codes": carried,
            "uninvested_codes": uninvested,
        })

    # Each sleeve is measured in local units. No historical FX is available.
    successful = [item["metrics"] for item in per_symbol_results if "metrics" in item]
    markets = {m.get("market", market or "cn_a") for m in successful}
    currencies = {m.get("currency", "unknown") for m in successful}
    portfolio_market = next(iter(markets)) if len(markets) == 1 else "mixed"
    # Weekend bars enter the union calendar when crypto is present.
    annualization_market = "crypto" if "crypto" in markets else portfolio_market
    portfolio_metrics = _portfolio_metrics_from_nav(
        combined_nav, initial_capital, annualization_market, risk_free_rate, trade_total,
        n_symbols=n_symbols,
    )
    portfolio_metrics["market"] = portfolio_market
    portfolio_metrics["currencies"] = sorted(currencies)
    portfolio_metrics["base_currency"] = next(iter(currencies)) if len(currencies) == 1 else None
    portfolio_metrics["currency_basis"] = "local_returns_without_fx"
    portfolio_metrics["failed_codes"] = [c for c in codes if c not in nav_by_symbol]
    portfolio_metrics["successful_symbols"] = len(nav_by_symbol)

    result = BacktestResult()
    result.daily_nav = combined_nav
    result.trades = []  # Per-symbol summaries are available in per_symbol.
    result.signals = []
    result.metrics = portfolio_metrics
    # Attach per-symbol breakdown.
    result.per_symbol = per_symbol_results
    return result


def _portfolio_metrics_from_nav(
    daily_nav: list[dict[str, Any]],
    initial_capital: float,
    market: str,
    risk_free_rate: float,
    trade_count: int,
    *,
    n_symbols: int,
) -> dict[str, Any]:
    """Compute portfolio-level metrics from a combined NAV series.

    Mirrors the metric keys emitted by ``_simulate`` so the portfolio
    result is API-compatible with the single-instrument backtest,
    PLUS an extra ``mode`` and ``universe_size`` key so callers know
    they are looking at a cross-sectional run.
    """
    if not daily_nav:
        return {
            "mode": "cross_sectional",
            "universe_size": n_symbols,
            "trade_count": trade_count,
            "error": "empty_nav",
        }

    nav_series = pd.Series([initial_capital] + [d["nav"] for d in daily_nav], dtype=float)
    daily_returns = nav_series.pct_change().dropna()
    final_nav = float(nav_series.iloc[-1])
    total_return = (final_nav - initial_capital) / initial_capital

    cummax = nav_series.cummax()
    drawdown = (nav_series - cummax) / cummax
    max_drawdown = float(drawdown.min()) if not drawdown.empty else 0.0

    annualization = annualization_factor_for(market)
    annual_return = (
        float(daily_returns.mean() * annualization)
        if len(daily_returns) > 1
        else 0.0
    )
    if len(daily_returns) > 1 and daily_returns.std() > 0:
        annual_vol = float(daily_returns.std() * np.sqrt(annualization))
        sharpe = (annual_return - risk_free_rate) / annual_vol if annual_vol > 0 else 0.0
    else:
        sharpe = 0.0

    trading_days = len(daily_nav)
    years = trading_days / annualization if trading_days > 0 else 1
    annualized_return = (
        (1 + total_return) ** (1 / years) - 1 if years > 0 and total_return > -1
        else total_return
    )

    return {
        "mode": "cross_sectional",
        "universe_size": n_symbols,
        "initial_capital": round(initial_capital, 2),
        "final_nav": round(final_nav, 2),
        "total_return": round(total_return * 100, 2),
        "annualized_return": round(annualized_return * 100, 2),
        "max_drawdown": round(max_drawdown * 100, 2),
        "sharpe_ratio": round(sharpe, 2),
        "trade_count": trade_count,
        "trading_days": trading_days,
        "annualization_factor": annualization,
        "risk_free_rate": risk_free_rate,
        "market": market,
    }


# ---------------------------------------------------------------------------
# Walk-forward (out-of-sample) evaluation
# ---------------------------------------------------------------------------


def run_walk_forward(
    backtest_config: dict[str, Any],
    *,
    train_pct: float = 0.6,
    n_folds: int = 3,
    db: Any | None = None,
) -> dict[str, Any]:
    """Run a walk-forward evaluation across multiple out-of-sample folds.

    Each fold partitions the full date range into a contiguous train
    segment (used to pick parameters / fit the strategy) and a contiguous
    test segment (used to score out-of-sample performance). The split is
    *anchored on dates*, not on bar count, so train/test boundaries stay
    stable across re-runs.

    Args:
        backtest_config: Dict of keyword arguments forwarded to
            ``run_backtest`` (``etf_code``, ``strategy_type``, ``params``,
            ``start_date``, ``end_date``, ...). ``start_date`` and
            ``end_date`` may be ``date`` objects or ISO strings.
        train_pct: Fraction of the date range used for training
            (default 0.6 → 60% train / 40% test per fold).
        n_folds: Number of rolling folds. Default 3.
        db: Optional SQLAlchemy session passed through to the engine.

    Returns:
        Dict with:
          - ``folds``: list of per-fold results, each containing
            ``train_start``, ``train_end``, ``test_start``, ``test_end``,
            ``train_metrics``, ``test_metrics``, ``ic``.
          - ``test_metrics_overall``: aggregated test-set metrics.
          - ``ic_per_fold``: list of per-fold information coefficients.

    Notes:
        This is a new entry point and does NOT modify ``run_backtest``.
        Callers (e.g. an admin UI or offline research notebook) can use
        it to get an honest out-of-sample estimate without changing
        the existing backtest API surface.
    """
    if n_folds < 1:
        raise ValueError("n_folds must be >= 1")
    if not (0 < train_pct < 1):
        raise ValueError("train_pct must be in (0, 1)")

    start = _coerce_date(backtest_config.get("start_date"))
    end = _coerce_date(backtest_config.get("end_date"))
    if start is None or end is None or end <= start:
        raise ValueError(
            "run_walk_forward requires valid start_date and end_date "
            "with end_date > start_date"
        )

    total_days = (end - start).days + 1
    train_days = int(total_days * train_pct)
    if train_days < 1:
        raise ValueError("train_pct too small for the given date range")

    # We slide the test window forward across the date range so that
    # each fold's TEST segment is contiguous and non-overlapping with
    # the others (anchored partition).
    test_pool = total_days - train_days
    n_folds = min(n_folds, test_pool)

    folds: list[dict[str, Any]] = []
    ic_per_fold: list[float | None] = []

    # Optional explicit param grid; if absent we fall back to a small
    # default grid based on the strategy_type. This keeps backward
    # compatibility for callers that don't supply one.
    backtest_config = dict(backtest_config)
    param_grid = backtest_config.pop("param_grid", None)
    strategy_type = backtest_config.get("strategy_type")
    if param_grid is None and strategy_type is not None:
        param_grid = _default_param_grid(strategy_type, backtest_config.get("params", {}))

    for k in range(n_folds):
        train_start = start
        test_start = start + timedelta(days=train_days + k * test_pool // n_folds)
        train_end = test_start - timedelta(days=1)
        test_end = start + timedelta(days=train_days + (k + 1) * test_pool // n_folds - 1)

        # 1) Grid-search on the train window. Pick the params with the
        #    best Sharpe (tie-broken by total_return). The chosen
        #    params are then applied to the test window.
        best_params, best_score, all_scores = _select_best_params(
            base_cfg=backtest_config,
            param_grid=param_grid,
            train_start=train_start,
            train_end=train_end,
            db=db,
        )

        train_cfg = dict(backtest_config)
        train_cfg["start_date"] = train_start
        train_cfg["end_date"] = train_end
        train_cfg["params"] = best_params
        train_result = run_backtest(db=db, **train_cfg)

        test_cfg = dict(backtest_config)
        test_cfg["start_date"] = test_start
        test_cfg["end_date"] = test_end
        test_cfg["params"] = best_params
        test_result = run_backtest(db=db, **test_cfg)

        ic = _compute_ic(test_result, train_result)
        ic_per_fold.append(ic)

        folds.append({
            "fold_index": k,
            "train_start": train_start.isoformat(),
            "train_end": train_end.isoformat(),
            "test_start": test_start.isoformat(),
            "test_end": test_end.isoformat(),
            "train_metrics": train_result.metrics,
            "test_metrics": test_result.metrics,
            "ic": ic,
            # New: chosen params from the train grid search (quant P0-5)
            "chosen_params": best_params,
            "train_score": best_score,
            "all_grid_scores": all_scores,
            "search_count": len(all_scores),
        })

    return {
        "folds": folds,
        "search_count": sum(f["search_count"] for f in folds),
        "test_metrics_overall": _aggregate_test_metrics(folds),
        "ic_per_fold": ic_per_fold,
    }


def _coerce_date(value: Any) -> date | None:
    """Best-effort coerce ``value`` into a ``date`` for partitioning."""
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except AdjustmentDiscontinuity:
            raise
        except ValueError:
            return None
    return None


def _compute_ic(test_result: BacktestResult, train_result: BacktestResult) -> float | None:
    """Information coefficient proxy for a fold.

    Defined as the Pearson correlation between the test-window daily
    returns of the strategy and the (lagged) signal strength. Returns
    ``None`` when the fold does not have enough observations to
    compute a correlation meaningfully.
    """
    if test_result.signals is None or len(test_result.signals) < 3:
        return None
    if test_result.daily_nav is None or len(test_result.daily_nav) < 3:
        return None

    nav_series = pd.Series(
        [d["nav"] for d in test_result.daily_nav],
        dtype=float,
    )
    daily_returns = nav_series.pct_change().dropna()

    signals_by_date = {
        s["date"]: abs(float(s.get("signal_strength", 0)))
        for s in test_result.signals
    }
    sig_strength = pd.Series(
        [
            signals_by_date.get(d["date"], 0.0)
            for d in test_result.daily_nav[1:]  # align with returns
        ],
        dtype=float,
    )

    if len(sig_strength) != len(daily_returns):
        # Misalignment — fail soft with None rather than crashing.
        return None
    if sig_strength.std() == 0 or daily_returns.std() == 0:
        return None

    corr = float(np.corrcoef(sig_strength.to_numpy(), daily_returns.to_numpy())[0, 1])
    if np.isnan(corr):
        return None
    return round(corr, 4)


def _aggregate_test_metrics(folds: list[dict[str, Any]]) -> dict[str, Any]:
    """Average key metrics across folds' test segments."""
    keys = [
        "total_return",
        "annualized_return",
        "max_drawdown",
        "sharpe_ratio",
        "win_rate",
        "trade_count",
    ]
    agg: dict[str, Any] = {}
    for k in keys:
        values = [
            f["test_metrics"][k]
            for f in folds
            if "error" not in f["test_metrics"] and k in f["test_metrics"]
        ]
        if values:
            agg[f"avg_{k}"] = round(float(np.mean(values)), 2)
            agg[f"min_{k}"] = round(float(np.min(values)), 2)
            agg[f"max_{k}"] = round(float(np.max(values)), 2)
    return agg


# ---------------------------------------------------------------------------
# Walk-forward grid search (quant P0-5)
# ---------------------------------------------------------------------------


def _default_param_grid(
    strategy_type: str,
    base_params: dict[str, Any],
) -> list[dict[str, Any]] | None:
    """Return a small default grid for the given strategy type.

    The grids below are intentionally small (4-8 candidates) — the goal
    is to differentiate trends across the train window, not to do a
    full hyper-parameter sweep. Returns ``None`` when no sensible grid
    is known for the strategy, in which case the caller falls back to
    using ``base_params`` for every fold.
    """
    if strategy_type in {"momentum", "price_momentum"}:
        # Vary window × threshold around the base params
        window = int(base_params.get("momentum_window", 20))
        threshold = float(base_params.get("threshold", 0.05))
        return [
            {"momentum_window": max(5, window - 5), "threshold": threshold,
             "holding_period": int(base_params.get("holding_period", 20))},
            {"momentum_window": window, "threshold": threshold,
             "holding_period": int(base_params.get("holding_period", 20))},
            {"momentum_window": window + 5, "threshold": threshold,
             "holding_period": int(base_params.get("holding_period", 20))},
            {"momentum_window": window, "threshold": max(0.01, threshold * 0.75),
             "holding_period": int(base_params.get("holding_period", 20))},
            {"momentum_window": window, "threshold": threshold * 1.25,
             "holding_period": int(base_params.get("holding_period", 20))},
        ]
    if strategy_type in {"mean_reversion", "z_score_reversion"}:
        window = int(base_params.get("lookback_window", 20))
        z = float(base_params.get("z_score_threshold", base_params.get("z_threshold", 2.0)))
        return [
            {"lookback_window": max(5, window - 5), "z_score_threshold": z,
             "holding_period": int(base_params.get("holding_period", 5))},
            {"lookback_window": window, "z_score_threshold": z,
             "holding_period": int(base_params.get("holding_period", 5))},
            {"lookback_window": window + 5, "z_score_threshold": z,
             "holding_period": int(base_params.get("holding_period", 5))},
            {"lookback_window": window, "z_score_threshold": max(0.5, z * 0.8),
             "holding_period": int(base_params.get("holding_period", 5))},
            {"lookback_window": window, "z_score_threshold": min(4.0, z * 1.2),
             "holding_period": int(base_params.get("holding_period", 5))},
        ]
    if strategy_type == "rsi":
        period = int(base_params.get("rsi_period", 14))
        return [
            {"rsi_period": max(5, period - 4), "overbought": 70, "oversold": 30,
             "holding_period": int(base_params.get("holding_period", 5))},
            {"rsi_period": period, "overbought": 70, "oversold": 30,
             "holding_period": int(base_params.get("holding_period", 5))},
            {"rsi_period": period + 4, "overbought": 70, "oversold": 30,
             "holding_period": int(base_params.get("holding_period", 5))},
        ]
    # Unknown strategy — no grid available
    return None


def _select_best_params(
    *,
    base_cfg: dict[str, Any],
    param_grid: list[dict[str, Any]] | None,
    train_start: date,
    train_end: date,
    db: Any | None,
) -> tuple[dict[str, Any], float, list[dict[str, Any]]]:
    """Grid-search the train window and return the best params.

    The scoring function is the *Sharpe ratio* on the train window, with
    total_return as the tie-breaker. Returns
    ``(chosen_params, best_score, all_scores)``. If ``param_grid`` is
    ``None`` or empty, the function falls back to ``base_cfg["params"]``
    with a score of ``0.0`` and an empty ``all_scores`` list.
    """
    base_params = dict(base_cfg.get("params") or {})

    if not param_grid:
        return base_params, 0.0, []

    best_params: dict[str, Any] = base_params
    best_score: float = -np.inf
    all_scores: list[dict[str, Any]] = []

    for candidate in param_grid:
        # Merge over the base so any un-specified param still inherits.
        merged = {**base_params, **candidate}
        cfg = dict(base_cfg)
        cfg["start_date"] = train_start
        cfg["end_date"] = train_end
        cfg["params"] = merged
        try:
            res = run_backtest(db=db, **cfg)
        except AdjustmentDiscontinuity:
            raise
        except Exception as exc:  # noqa: BLE001 — keep walk-forward alive
            all_scores.append({"params": merged, "error": str(exc)})
            continue

        m = res.metrics or {}
        if "error" in m:
            all_scores.append({"params": merged, "error": m["error"]})
            continue

        sharpe = float(m.get("sharpe_ratio") or 0.0)
        score = sharpe
        all_scores.append({
            "params": merged,
            "sharpe_ratio": sharpe,
            "total_return": m.get("total_return"),
            "max_drawdown": m.get("max_drawdown"),
        })

        # Tie-break: higher total_return wins.
        cur_ret = float(m.get("total_return") or 0.0)
        if (score > best_score) or (
            score == best_score and cur_ret > float(
                best_params.get("_tiebreak_return", float("-inf"))
            )
        ):
            best_score = score
            best_params = merged
            # stash tiebreaker; stripped before returning
            best_params = {**merged, "_tiebreak_return": cur_ret}

    # Strip the tiebreaker helper before handing params to the test run.
    clean = {k: v for k, v in best_params.items() if k != "_tiebreak_return"}
    if best_score == -np.inf:
        # Every candidate failed — fall back to base params, score=0.
        return base_params, 0.0, all_scores
    return clean, float(best_score), all_scores
