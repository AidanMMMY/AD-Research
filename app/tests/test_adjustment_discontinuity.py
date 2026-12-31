from datetime import date
from types import SimpleNamespace as Bar

import pytest

from app.data.adjustment_quality import (
    AdjustmentDiscontinuity,
    check_bars,
    check_indicator_history,
    suspect,
)
from app.data.repositories.price_repository import _bars_to_dataframe


@pytest.mark.parametrize(
    ("day", "end", "close", "last", "a", "b", "real"),
    [
        ("2022-10-24", "2022-10-25", 1501.28, 1479.75, 7.5546, 0.87373790, 7.5544),
        ("2024-12-31", "2025-01-02", 1524.0, 1488.0, 0.94206771, 8.1454, 8.1459),
    ],
)
def test_raw_stays_readable_until_dated_evidence_restores_adjustment(
    day, end, close, last, a, b, real
):
    bars = [
        Bar(
            etf_code="600519.SH",
            trade_date=date.fromisoformat(d),
            pre_close=close,
            open=c,
            high=c,
            low=c,
            close=c,
            volume=10,
            amount=10,
            adj_factor=f,
            change_pct=0,
            turnover_rate=None,
        )
        for d, c, f in [(day, close, a), (end, last, b)]
    ]
    with pytest.raises(AdjustmentDiscontinuity) as err:
        _bars_to_dataframe(bars, True)
    assert err.value.detail["end"] == end
    assert list(_bars_to_dataframe(bars, False).close) == [close, last]
    for bar in bars:
        bar.adj_factor = real
    data = _bars_to_dataframe(bars, True)
    assert data.adj_close.iloc[1] / data.adj_close.iloc[0] == pytest.approx(last / close)


def test_reference_dividend_split_cross_market_and_multi_code():
    a, b = date(2024, 12, 31), date(2025, 1, 2)
    assert not suspect("X.SH", a, b, 100, 98, 5, 500 / 98, 98)
    assert not suspect("X.US", a, b, 100, 10, 1, 10)
    assert not suspect("X.SH", a, b, 100, 50, 1, 2, 50)
    assert suspect("X.SH", a, b, 100, 101, 1, 1.04, 100)
    assert not suspect("X.US", a, b, 100, 101, 1, 1.04, 100)
    assert suspect("X.US", a, b, 100, 101, 1, 10)
    assert not suspect("X.SH", a, b, 100, 101, 8.1459, 8.1454, 100)
    check_bars([Bar(etf_code="X.SH"), Bar(etf_code="Y.SH")])
    with pytest.raises(AdjustmentDiscontinuity) as err:
        check_indicator_history(None, "600519.SH", a, b)
    assert err.value.detail["code"] == "indicator_history_quarantined"
