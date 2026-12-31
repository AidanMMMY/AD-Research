from datetime import date, timedelta

import pytest

from app.models.etf import InstrumentDailyBar
from app.services.analysis_service import AnalysisService, matched_correlations


@pytest.mark.parametrize("method", ["pearson", "spearman"])
def test_noncoincident_periods_and_unknown_are_not_zero(method):
    a = dict(enumerate([10, 12, 13, 11, 16, 18, 20]))
    b = {i: v * 2 for i, v in a.items() if i != 3}
    data = {"A": a, "B": b, "flat": dict.fromkeys(a, 12), "late": {k + 10: v for k, v in a.items()}}
    r = matched_correlations([*data, "none"], data, method)
    assert r["observations"][0] == [6, 4, 6, 0, 0]
    assert r["interval_bounds"][0][3:] == [None, None]
    assert r["matrix"][0][:2] == pytest.approx([1, 1])
    assert r["matrix"][0][2:] == [None, None, None]
    assert r["matrix"][1][0] == r["matrix"][0][1]
    assert r["matrix"][2][2] is None


def test_bounded_quote_read_adjustments_and_gap(db_session):
    for key in ["A", "B"]:
        for i, value in enumerate([70, 10, 12, 13, 11, 16, 18, 20]):
            if key == "B" and i == 4:
                continue
            factor = 2 if key == "B" and i > 4 else 1
            db_session.add(
                InstrumentDailyBar(
                    etf_code=key,
                    trade_date=date(2025, 1, 2) + timedelta(days=i),
                    adj_factor=factor,
                    close=value / factor,
                    open=value,
                    high=value,
                    low=value,
                    volume=12,
                )
            )
    db_session.flush()
    result = AnalysisService(db_session).correlation_matrix(["A", "B", "A"], window=6)
    assert result["codes"] == ["A", "B"]
    assert result["observations"] == [[6, 4], [4, 6]]
    assert result["interval_bounds"][0][1] == ["2025-01-03", "2025-01-09"]
    assert result["interval_bounds"][1][0] == result["interval_bounds"][0][1]
    assert result["matrix"][0][1] == pytest.approx(1)
    result = AnalysisService(db_session).correlation_matrix(["A", "B"], window=2)
    assert result["matrix"][0][1] is None
    assert result["interval_bounds"][0][1] == ["2025-01-07", "2025-01-09"]


def test_pair_bounds_exclude_unmatched_edges_and_keep_interior_gaps():
    dates = [date(2026, 1, i) for i in range(1, 10)]
    a = {day: i + 1 for i, day in enumerate(dates)}
    b = {day: a[day] for day in dates[1:-1] if day != dates[4]}
    result = matched_correlations(["A", "B"], {"A": a, "B": b}, "pearson")
    assert result["observations"][0][1] == 4
    assert result["interval_bounds"][0][1] == ["2026-01-02", "2026-01-08"]


def test_reject_suspect_correlation_window_but_allow_clean_recent_quotes(db_session):
    from app.data.adjustment_quality import AdjustmentDiscontinuity

    for symbol in ["BAD.SH", "OK.SH"]:
        for i in range(6):
            db_session.add(
                InstrumentDailyBar(
                    etf_code=symbol,
                    trade_date=date(2025, 8, 1) + timedelta(days=i),
                    adj_factor=2 if symbol == "BAD.SH" and i == 0 else 1,
                    close=200 if symbol == "BAD.SH" and i == 0 else 100 + i,
                    open=100, low=95, high=201, volume=12,
                )
            )
    db_session.flush()
    svc = AnalysisService(db_session)
    with pytest.raises(AdjustmentDiscontinuity) as err:
        svc.correlation_matrix(["OK.SH", "BAD.SH"], window=5)
    assert err.value.detail["symbol"] == "BAD.SH"
    result = svc.correlation_matrix(["OK.SH", "BAD.SH"], window=4)
    assert result["observations"] == [[4, 4], [4, 4]]
