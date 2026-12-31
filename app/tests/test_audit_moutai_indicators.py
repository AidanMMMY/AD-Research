"""No database needed. Synthetic prices check scale, date and null handling."""

import numpy as np
import pandas as pd
import pytest

from app.data.indicators.technical import calc_atr
from scripts.audit_moutai_indicators import (
    CODE,
    METRICS,
    PRICE,
    differences,
    legacy_control,
    replay,
    validate,
)


@pytest.fixture
def history():
    # Quoted price halves on day 321, without a change of economic value.
    n = np.arange(360)
    factor = np.where(n < 320, 1.0, 2.0)
    raw = (100.0 + np.sin(n / 3)) / factor
    return pd.DataFrame(
        {
            "etf_code": CODE,
            "trade_date": pd.bdate_range("2023-01-03", periods=len(n)).date,
            "open": raw,
            "high": raw + 1 / factor,
            "low": raw - 1 / factor,
            "close": raw,
            "volume": 100,
            "amount": raw * 100,
            "adj_factor": factor,
            "stored": True,
        }
    )


def test_price_scale_matches_truncated_calculation_and_no_signal_moves(history):
    fixed, rolling = replay(history)
    frozen, _ = replay(history.iloc[:320])
    pd.testing.assert_frame_equal(rolling.iloc[:320], frozen, rtol=1e-7, atol=1e-7)
    unchanged = [k for k in METRICS if k not in PRICE]
    pd.testing.assert_frame_equal(rolling[unchanged], fixed[unchanged])
    assert rolling.at[319, "ma5"] == pytest.approx(fixed.at[319, "ma5"] * 2)


def test_mixed_high_low_reproduces_old_series_but_must_not_be_promoted(history):
    fixed, _ = replay(history)
    legacy = fixed.copy()
    legacy["atr14"] = calc_atr(history.high, history.low, history.close * history.adj_factor / 2)
    start, end, anchor = history.trade_date.iloc[[299, 319, 320]]
    result = legacy_control(history, fixed, legacy, start, end, anchor)
    assert result["mixed_atr_matches"] == result["all_fields_match"] == 21
    assert result["atr_change_gt_one_yuan"] == 21
    assert result["largest_atr_change_at_same_anchor"]["corrected"] == 1.0
    assert fixed.at[319, "atr14"] == pytest.approx(1.0)
    assert legacy_control(history, fixed, fixed, start, end, anchor)["mixed_atr_matches"] == 0


def test_per_column_rounding_and_nulls():
    a = pd.DataFrame(1.0, index=[0], columns=METRICS)
    b = a.copy()
    b.loc[0, ["ma5", "return_1w"]] += 1e-5
    b.loc[0, "sharpe_1y"] = np.nan
    assert differences(a, b).iloc[0].to_dict() == {key: key == "return_1w" for key in METRICS}


def test_reject_wrong_snapshot_and_identity(history):
    with pytest.raises(ValueError, match="scope"):
        validate(history)
    with pytest.raises(ValueError, match="Ambiguous"):
        validate(history.assign(etf_code="512000.SH"))
    with pytest.raises(ValueError, match="Ambiguous"):
        validate(history.iloc[::-1])
