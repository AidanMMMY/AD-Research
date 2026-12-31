"""A-share cumulative factors — provider matching, daily quarantine, paired writes."""

import subprocess
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd
import pytest
from sqlalchemy import event

from app.core.exceptions import DataProviderError
from app.data.pipelines.a_share_stock_daily import AStockDailyPipeline
from app.data.providers.tushare_provider import TushareProvider
from app.models.etf import AdjFactorHistory, ETFInfo, InstrumentDailyBar

DAY = date(2022, 10, 25)
PREV = date(2022, 10, 24)
CODE = "600519.SH"
OTHER = "000858.SZ"


def provider(rows):
    source = TushareProvider.__new__(TushareProvider)
    source._limiter = MagicMock()
    source._pro = MagicMock()
    source._pro.daily.return_value = pd.DataFrame(
        [{"ts_code": code, "trade_date": "20221025", "close": 10} for code in (CODE, OTHER)]
    )
    source._pro.adj_factor.return_value = pd.DataFrame(
        rows, columns=["ts_code", "trade_date", "adj_factor"]
    )
    return source


def pipeline(db, monkeypatch):
    monkeypatch.setattr(
        "app.data.pipelines.a_share_stock_daily.cache_invalidate_pattern", MagicMock()
    )
    instance = AStockDailyPipeline.__new__(AStockDailyPipeline)
    instance.db = db
    return instance


def bar(af, close=1479.75, pre=1501.28, code=CODE, day=DAY):
    return {"etf_code": code, "trade_date": day, "close": close, "pre_close": pre, "adj_factor": af}


def test_legacy_script_is_inert_even_without_app_or_db():
    script = Path(__file__).resolve().parents[3] / "scripts/normalize_adj_factor_to_latest_one.py"
    result = subprocess.run([sys.executable, "-IS", str(script)], capture_output=True, check=False)
    assert result.returncode == 2
    assert "未连接数据库" in result.stderr.decode()


@pytest.mark.parametrize("bad", [None, float("nan"), float("inf"), -1, 0, 1e-10, 1e10])
def test_partial_keeps_real_one_without_synthetic_defaults(bad):
    source = provider([(CODE, "20221025", bad), (OTHER, "20221025", 1)])
    paired = source.fetch_daily_all_market(DAY)
    assert paired.etf_code.tolist() == [OTHER]
    assert paired.adj_factor.tolist() == [1]
    assert paired.attrs["rejected_bars"] == 1


def test_weekly_response_outside_scope_and_ambiguous_pairs():
    source = provider(
        [
            (CODE, "20221025", 1),
            (CODE, "20221025", 7.5546),
            (CODE, "invalid", 7),
            (CODE, "20221024", 7),
            (CODE, "20221026", 7),
            ("600809.SH", "20221025", 7),
            (OTHER, "20221025", 17.9972),
            (OTHER, "20221025", 17.9972),
        ]
    )
    result = source.fetch_adj_factor(ts_code=f"{CODE},{OTHER}", start_date=DAY, end_date=DAY)
    assert result.to_dict("records") == [
        {"etf_code": OTHER, "trade_date": DAY, "adj_factor": 17.9972}
    ]


def test_no_matching_factor_cannot_overwrite_existing_stock_bars():
    source = provider([(CODE, "20221024", 7.5546)])
    with pytest.raises(DataProviderError):
        source.fetch_daily_all_market(DAY)
    assert source.fetch_daily_bars([CODE], DAY, DAY).empty


def test_invalid_dates_are_rejected_even_when_entire_response_is_malformed():
    source = provider([(CODE, "bad", 7.5546)])
    with pytest.raises(DataProviderError):
        source.fetch_adj_factor(ts_code=CODE, start_date=DAY, end_date=DAY)


def test_factor_timeout_does_not_become_one():
    source = provider([])
    source._pro.adj_factor.side_effect = TimeoutError()
    with pytest.raises(DataProviderError):
        source.fetch_daily_all_market(DAY)
    assert source.fetch_daily_bars([CODE], DAY, DAY).empty


def test_stock_reset_with_unchanged_reference_isolated(db_session, monkeypatch):
    instance = pipeline(db_session, monkeypatch)
    db_session.add(InstrumentDailyBar(**bar(7.5546, close=1501.28, day=PREV)))
    db_session.commit()
    assert instance.load(pd.DataFrame([bar(7.5546)])) == 1
    data = pd.DataFrame([bar(0.87373790), bar(17.9972, code=OTHER)])
    assert instance.load(data) == 1
    for model in (InstrumentDailyBar, AdjFactorHistory):
        assert db_session.get(model, (CODE, DAY)).adj_factor == Decimal("7.5546")
        assert db_session.get(model, (OTHER, DAY)).adj_factor == Decimal("17.9972")


@pytest.mark.parametrize(
    ("old", "new", "closing", "reference"),
    [(1, 2, 5, 5), (2, 1, 20, 20), (0.94206771, 8.1454, 9.75, 10)],
)
def test_ex_date_and_return_to_cumulative_are_allowed(
    db_session, monkeypatch, old, new, closing, reference
):
    instance = pipeline(db_session, monkeypatch)
    db_session.add(InstrumentDailyBar(**bar(old, close=10, day=PREV)))
    db_session.commit()
    assert instance.load(pd.DataFrame([bar(new, closing, reference)])) == 1
    assert db_session.get(AdjFactorHistory, (CODE, DAY)).adj_factor == Decimal(str(new))


def test_daily_history_error_leaves_no_half_pair(db_session, monkeypatch):
    instance = pipeline(db_session, monkeypatch)
    fail = MagicMock(side_effect=RuntimeError("history unavailable"))
    monkeypatch.setattr(instance, "_load_adj_factor_history", fail)
    committed = MagicMock()
    event.listen(db_session, "after_commit", committed)
    with pytest.raises(RuntimeError, match="history unavailable"):
        instance.load(pd.DataFrame([bar(7.5546)]))
    committed.assert_not_called()
    assert db_session.get(InstrumentDailyBar, (CODE, DAY)) is None


def test_direct_load_cannot_invoke_column_default(db_session, monkeypatch):
    instance = pipeline(db_session, monkeypatch)
    with pytest.raises(ValueError, match="cumulative"):
        instance.load(pd.DataFrame([bar(1)]).drop(columns="adj_factor"))
    assert instance.load(pd.DataFrame([bar(None)])) == 0
    assert db_session.get(InstrumentDailyBar, (CODE, DAY)) is None


def test_etl_reports_quarantine_as_partial(db_session, monkeypatch):
    source = provider([(CODE, "20221025", 0.8737379), (OTHER, "20221025", 17.9972)])
    source._pro.daily.return_value = pd.DataFrame(
        [
            {
                "ts_code": code,
                "trade_date": "20221025",
                "open": 1480,
                "low": 1400,
                "high": 1500,
                "pre_close": 1501.28,
                "close": 1479.75,
            }
            for code in (CODE, OTHER)
        ]
    )
    for code in (CODE, OTHER):
        db_session.add(
            ETFInfo(code=code, name=code, instrument_type="STOCK", market="A股", status="active")
        )
    db_session.add(InstrumentDailyBar(**bar(7.5546, close=1501.28, day=PREV)))
    db_session.commit()
    monkeypatch.setattr("app.data.pipelines.a_share_stock_daily.TushareProvider", lambda: source)
    monkeypatch.setattr(
        "app.data.pipelines.a_share_stock_daily.cache_invalidate_pattern", MagicMock()
    )
    instance = AStockDailyPipeline(db_session, target_date=DAY)
    result = instance.run()
    assert result.success and result.records == 1 and result.quality == "incomplete_coverage"
    assert instance._log.status == "partial"
    assert instance._log.extra_data["rejected_bars"] == 1
    assert db_session.get(InstrumentDailyBar, (CODE, DAY)) is None
    assert db_session.get(AdjFactorHistory, (OTHER, DAY)).source == "tushare"
