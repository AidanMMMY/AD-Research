"""Build comparable OHLC series without changing the raw execution bars."""

import pandas as pd


def adjusted_ohlc(bars: pd.DataFrame, close_column: str = "adj_close") -> pd.DataFrame:
    """Scale all quotes to the same basis as the supplied adjusted close."""
    frame = bars.copy()
    raw_close = pd.to_numeric(frame["close"], errors="coerce")
    adjusted_close = pd.to_numeric(frame[close_column], errors="coerce")
    ratio = adjusted_close / raw_close.where(raw_close > 0)
    for name in ("open", "high", "low"):
        if name in frame:
            frame[name] = pd.to_numeric(frame[name], errors="coerce") * ratio
    frame["raw_close"] = raw_close
    frame["close"] = adjusted_close
    return frame
