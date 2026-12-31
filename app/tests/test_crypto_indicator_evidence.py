"""Cross-route regressions for price evidence, dates, and score input quality."""

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import HTTPException

from app.api.v1.crypto import get_crypto_indicator_history, get_crypto_indicators, get_crypto_score
from app.api.v1.scoring import get_etf_score
from app.models.etf import ETFIndicator, ETFInfo, InstrumentDailyBar
from app.models.scoring import ETFScore, ScoreTemplate
from app.services import indicator_service
from app.services.indicator_service import IndicatorService
from app.services.scoring_service import ScoringService

DAY = date(2024, 9, 10)


@pytest.fixture(autouse=True)
def local_cache(monkeypatch):
    cache = {}
    monkeypatch.setattr(indicator_service, "cache_get", cache.get)
    monkeypatch.setattr(indicator_service, "cache_set", lambda k, v, ttl: cache.update({k: v}))
    return cache


def add(
    db,
    code="BTC.US",
    day=DAY,
    *,
    ma=2,
    market="CRYPTO",
    kind="CRYPTO",
    bar=True,
    score=False,
    **values,
):
    if not db.get(ETFInfo, code):
        db.add(ETFInfo(code=code, name=code, market=market, instrument_type=kind, status="active"))
        db.flush()
    if bar:
        prices = {"open": 2, "high": 3, "low": 1, "close": 2, "volume": 100, "amount": 200}
        prices.update(values)
        db.add(InstrumentDailyBar(etf_code=code, trade_date=day, **prices))
    db.add(ETFIndicator(etf_code=code, trade_date=day, ma20=ma, rsi14=0))
    if score:
        if not db.get(ScoreTemplate, 1):
            db.add(ScoreTemplate(id=1, name="default", is_default=True, weights={}))
            db.flush()
        db.add(ETFScore(etf_code=code, trade_date=day, template_id=1, composite_score=54))
    db.flush()


def test_history_bounds_and_limit_apply_after_filter_before_reordering(db_session):
    for lag in range(6):
        add(db_session, day=DAY - timedelta(days=lag), low=0 if lag in (0, 2) else 1)
    svc = IndicatorService(db_session)
    dates = [DAY - timedelta(days=n) for n in (5, 4, 3, 1)]
    for size in (2, 1, 5, 2):
        result = get_crypto_indicator_history("BTC.US", None, None, size, svc)
        assert [i.trade_date for i in result.items] == dates[-size:]
        assert result.count == min(4, size)
    assert [i.trade_date for i in svc.get_history("BTC.US")] == dates
    assert [i.trade_date for i in svc.get_history("BTC.US", dates[1], dates[2], limit=2)] == dates[
        1:3
    ]
    assert svc.get_history("BTC.US", dates[2], dates[1], limit=2) == []


@pytest.mark.parametrize(
    "bad",
    [
        {"low": 0},
        {"open": 4},
        {"close": None},
        {"high": 1},
        {"bar": False},
        {"is_synthetic": True},
        {"ma": 0},
        {"ma": -1},
    ],
)
def test_latest_never_falls_back_to_prior_indicator_or_score(db_session, bad):
    db = db_session
    add(db, day=DAY - timedelta(days=1), score=True)
    add(db, score=True, **bad)
    indicators = IndicatorService(db)
    assert indicators.get_latest("BTC.US") is None
    assert indicators.get_batch(["BTC.US"]).count == 0
    assert len(indicators.get_history("BTC.US")) == 1
    scores = ScoringService(db)
    assert scores.get_latest_score("BTC.US") is None
    with pytest.raises(HTTPException) as ex:
        get_etf_score("BTC.US", 1, None, scores)
    assert ex.value.status_code == 404
    assert get_etf_score("BTC.US", 1, DAY - timedelta(days=1), scores).composite_score == 54
    assert db.query(ETFIndicator).count() == db.query(ETFScore).count() == 2


def test_current_retired_pair_hidden_but_dated_archive_kept(db_session):
    code = "MATIC.US"
    add(db_session, code, score=True)
    add(db_session, code, DAY + timedelta(days=1), score=True)
    svc = IndicatorService(db_session)
    assert svc.get_latest(code) is None
    assert svc.get_batch([code]).count == 0
    assert [r.trade_date for r in svc.get_history(code)] == [DAY]
    scores = ScoringService(db_session)
    assert scores.get_latest_score(code) is None
    assert get_etf_score(code, 1, DAY, scores).trade_date == DAY
    with pytest.raises(HTTPException):
        get_etf_score(code, 1, DAY + timedelta(days=1), scores)


def test_expired_contract_and_old_redis_entries_do_not_reopen_bad_assets(db_session, local_cache):
    add(db_session, "PEPE.US", low=0)
    fake = {"etf_code": "PEPE.US", "trade_date": DAY.isoformat(), "ma20": 0}
    local_cache.update(
        {
            "indicator:latest:PEPE.US": fake,
            "indicator:history:PEPE.US:None:None": [fake],
            "indicator:batch:PEPE.US:all": {"items": [fake], "count": 1},
        }
    )
    svc = IndicatorService(db_session)
    assert svc.get_latest("PEPE.US") is None
    assert not svc.get_history("PEPE.US")
    assert not svc.get_batch(["PEPE.US"]).items
    assert all(k.startswith("indicator:") for k in local_cache)


def test_batch_by_identity_preserves_equity_without_bar_and_zero_rsi(db_session):
    db = db_session
    add(db, "BONK.US", kind="STOCK", low=0)
    add(db, "OTHER.US", market="US", low=0)
    add(db, "AAPL.US", market="US", kind="STOCK", bar=False, score=True)
    add(db, "510300.SH", market="A股", kind="ETF", bar=False)
    add(db, ma=None, score=True)
    svc = IndicatorService(db)
    result = svc.get_batch(["BONK.US", "BTC.US", "AAPL.US", "OTHER.US"], ["rsi14"])
    assert {r.etf_code for r in result.items} == {"AAPL.US", "BTC.US"}
    assert all(r.rsi14 == 0 for r in result.items)
    assert get_crypto_indicators("BTC.US", svc).rsi14 == 0
    assert svc.get_latest("510300").etf_code == "510300.SH"
    assert svc.get_history("510300")[0].trade_date == DAY
    scores = ScoringService(db)
    assert scores.get_latest_score("AAPL.US")["composite_score"] == 54
    assert get_crypto_score("BTC.US", scores)["composite_score"] == 54


def test_unfinished_utc_candle_hidden(db_session):
    add(db_session, day=datetime.now(UTC).date(), score=True)
    svc = IndicatorService(db_session)
    assert svc.get_latest("BTC.US") is None
    assert not svc.get_history("BTC.US")
    assert ScoringService(db_session).get_latest_score("BTC.US") is None


@pytest.mark.parametrize("manual", [True, False])
def test_bad_inputs_are_excluded_before_scoring(db_session, monkeypatch, manual):
    db = db_session
    add(db, score=True)
    add(db, "BAD.US", low=0)
    add(db, "TEST.US", ma=0)
    add(db, "510300.SH", market="A股", kind="ETF", bar=False)
    svc = ScoringService(db)
    seen = []

    def capture(template, indicators, day):
        seen.extend(i.etf_code for i in indicators)
        return len(indicators), {}

    monkeypatch.setattr(svc, "_calculate_scores_for_template", capture)
    monkeypatch.setattr(
        "app.services.scoring_service.try_cache_invalidate_pattern", lambda *a: None
    )
    svc.calculate_daily_scores(DAY if manual else None)
    assert sorted(seen) == ["510300.SH", "BTC.US"]


def test_automatic_null_market_is_an_isolated_window_not_all_markets(db_session, monkeypatch):
    db = db_session
    add(db, score=True)
    add(db, "STOCK.US", market="US", kind="STOCK", bar=False)
    add(db, "OTHER", market=None, kind="STOCK", bar=False)
    db.get(ETFInfo, "OTHER").market = None
    db.flush()
    svc = ScoringService(db)
    seen = []

    def capture(template, indicators, day):
        seen.append([i.etf_code for i in indicators])
        return len(indicators), {}

    monkeypatch.setattr(svc, "_calculate_scores_for_template", capture)
    monkeypatch.setattr(
        "app.services.scoring_service.try_cache_invalidate_pattern", lambda *a: None
    )
    assert svc.calculate_daily_scores() == {1: 3}
    assert sorted(seen) == [["BTC.US"], ["OTHER"], ["STOCK.US"]]
    assert {w["market"] for w in svc.last_score_windows} == {"US", "CRYPTO", None}
    assert all(w["indicators"] == w["written"] == 1 for w in svc.last_score_windows)
    assert all(w["date"] == DAY.isoformat() for w in svc.last_score_windows)
    seen.clear()
    assert svc.calculate_daily_scores(DAY) == {1: 3}
    assert len(seen) == len(svc.last_score_windows) == 1
    assert svc.last_score_windows[0]["scope"] == "explicit_date"


def test_empty_calculator_result_retains_input_count_without_upsert(db_session, monkeypatch):
    add(db_session, score=True)
    svc = ScoringService(db_session)
    monkeypatch.setattr(svc.calculator, "calculate_scores", lambda *a, **kw: {})
    monkeypatch.setattr(
        "app.services.scoring_service.try_cache_invalidate_pattern", lambda *a: None
    )
    assert svc.calculate_daily_scores(DAY) == {1: 0}
    assert svc.last_score_windows[0]["indicators"] == 1
    assert svc.last_score_windows[0]["written"] == 0
    assert db_session.query(ETFScore).one().composite_score == 54


def test_latest_batch_checks_each_asof_without_hiding_failed_member(db_session, local_cache):
    from app.data.adjustment_quality import AdjustmentDiscontinuity

    for code in ["ONE.US", "TWO.US"]:
        add(db_session, code, DAY, market="US", kind="ETF", adj_factor=1)
    add(db_session, "TWO.US", DAY - timedelta(days=1), market="US", kind="ETF", adj_factor=3)
    # A later suspect observation must not leak into the earlier indicator.
    db_session.add(
        InstrumentDailyBar(
            etf_code="ONE.US", trade_date=DAY + timedelta(days=1), close=2, adj_factor=4
        )
    )
    db_session.flush()
    svc = IndicatorService(db_session)
    assert svc.get_batch(["ONE.US"]).count == 1
    local_cache["indicator:v2:batch:ONE.US,TWO.US:all"] = {"items": [], "count": 0}
    with pytest.raises(AdjustmentDiscontinuity) as err:
        svc.get_batch(["ONE.US", "TWO.US"])
    assert err.value.detail["symbol"] == "TWO.US"
    assert err.value.detail["code"] == "indicator_history_quarantined"
    assert not any(k.startswith("indicator:v5:batch:ONE.US,TWO.US") for k in local_cache)
