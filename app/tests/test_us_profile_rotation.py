"""No provider calls, real accounts or external databases."""

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
import yfinance
from sqlalchemy.orm import sessionmaker

from app.core.etl_log_helper import _resolve_status
from app.models.etf import ETFInfo, InstrumentDailyBar
from app.scripts import us_profile as runner
from app.services.us_profile import (
    CANDIDATES,
    CHECKS,
    CORE,
    INSTRUMENTS,
    NY,
    eligible,
    plan_common,
    rotating_batch,
)
from app.services.venues import STOCKS

DAY = date(2026, 12, 31)
NOW = datetime(2026, 12, 31, 18, 12, tzinfo=NY)
NEXT = date(2027, 1, 4)
NAMES = ["MU.US", "NFLX.US", "PEP.US", "QCOM.US", "WMT.US"]


def quote(code, day=DAY):
    name = eligible(code, NOW)["name"]
    shares = CHECKS[code]["shares"]
    return {
        "symbol": code.removesuffix(".US"),
        "longName": name,
        "exchange": "NMS",
        "quoteType": "EQUITY",
        "currency": "USD",
        "regularMarketTime": int(datetime(day.year, day.month, day.day, 16, tzinfo=NY).timestamp()),
        "regularMarketPrice": 120.25,
        "marketCap": int(120.25 * shares),
        "sharesOutstanding": shares,
    }


def test_missing_priority_uses_trading_sessions():
    plan = {
        "missing": NAMES + list(CORE) + list(CANDIDATES) + ["ARM.US", "GOOG.US"],
        "quote_times": {"ADBE.US": "2026-12-28T21:00:01Z"},
    }
    first = rotating_batch(plan, DAY)
    assert first == ["MU.US", "NFLX.US", "PEP.US", "EBAY.US"]
    assert not rotating_batch(plan, date(2027, 1, 1))
    assert not rotating_batch(plan, date(2027, 1, 2))
    # Even a repeated rejection mustn't starve the remaining symbols or existing profiles.
    blocked = rotating_batch(plan, NEXT)
    assert blocked == ["NFLX.US", "PEP.US", "KLAC.US", "ADBE.US"]
    plan["quote_times"].update(dict.fromkeys(first, "2026-12-31T21:00:01Z"))
    assert set(rotating_batch(plan, NEXT)) == {"WMT.US", "QCOM.US", "KLAC.US", "ADBE.US"}
    assert not rotating_batch(
        {"missing": [], "quote_times": {"EBAY.US": "2026-12-31T21:00:01Z"}}, DAY
    )


def test_held_cannot_be_admitted_from_quote_or_plan(db_session):
    for code in ("ABT.US", "CVX.US"):
        with pytest.raises(ValueError, match="candidate_not_cleared"):
            eligible(code, NOW)
    with pytest.raises(ValueError, match="candidate_not_cleared"):
        eligible("KLAC.US", NOW - timedelta(days=1))
    with pytest.raises(ValueError, match="refresh_directory"):
        eligible("KLAC.US", NOW + timedelta(days=25))
    plan = plan_common(db_session, NOW)
    assert plan["held"] == {"ABT.US": "close_conflict", "CVX.US": "shares_conflict"}
    assert plan["reviewed_common"] == 19
    assert not set(CANDIDATES).intersection(INSTRUMENTS)
    assert CHECKS["PEP.US"]["cik"] == "0000077476"
    for code, proof in CHECKS.items():
        assert f'/edgar/data/{int(proof["cik"])}/' in proof["url"]
        assert proof["as_of"] <= proof["filed"] <= DAY.isoformat()
        assert proof["precision"] == (1_000_000 if code in {"EBAY.US", "QCOM.US"} else 1)


@pytest.fixture
def rotation(db_session, monkeypatch):
    codes = NAMES + ["EBAY.US", "KLAC.US"]
    responses = {code: quote(code) for code in codes}
    called, slept, invalidated = [], [], []
    for code in codes:
        db_session.add(
            ETFInfo(
                code=code,
                name=STOCKS[code][1],
                market="US",
                status="active",
                currency="USD",
                instrument_type="STOCK",
            )
        )
        for day in (DAY, NEXT):
            db_session.add(InstrumentDailyBar(etf_code=code, trade_date=day, close=120.25))
    db_session.commit()

    class Clock(datetime):
        current = NOW

        @classmethod
        def now(cls, tz=UTC):
            return cls.current.astimezone(tz)

    def fetch(symbol):
        called.append(symbol)
        response = responses[symbol + ".US"]
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(runner, "datetime", Clock)
    monkeypatch.setattr(runner, "time", SimpleNamespace(sleep=slept.append))
    monkeypatch.setattr(runner, "SessionLocal", sessionmaker(bind=db_session.get_bind()))
    monkeypatch.setattr(runner, "cache_invalidate_pattern", invalidated.append)
    monkeypatch.setattr(runner, "cache_delete", invalidated.append)
    monkeypatch.setattr(
        yfinance, "Ticker", lambda symbol: SimpleNamespace(get_info=lambda: fetch(symbol))
    )
    return SimpleNamespace(
        clock=Clock, quotes=responses, called=called, slept=slept, invalidated=invalidated
    )


def test_two_sessions_missing_first_and_persistent_evidence(db_session, rotation):
    plan = plan_common(db_session, NOW)
    result = runner.refresh_rotation(rotating_batch(plan, DAY), DAY)
    assert result["written"] == 4
    assert set(result["per_source"].values()) == {"created"}
    assert rotation.called == ["MU", "NFLX", "PEP", "EBAY"]
    assert rotation.slept == [3, 3, 3]
    assert "etf:list:venue2:*" in rotation.invalidated
    db_session.expire_all()
    pep = db_session.get(ETFInfo, "PEP.US")
    assert pep.us_profile["sec_check"] == CHECKS["PEP.US"]
    assert pep.us_profile["source"] == "yfinance"
    assert pep.market_cap == rotation.quotes["PEP.US"]["marketCap"]
    assert db_session.get(InstrumentDailyBar, ("PEP.US", DAY)).shares_outstanding is None
    plan = plan_common(db_session, NOW)
    assert set(rotating_batch(plan, DAY)) == {"QCOM.US", "WMT.US", "KLAC.US"}
    assert runner.refresh_rotation(["PEP.US"], DAY)["per_source"]["PEP.US"] == "no_newer_quote"
    rotation.clock.current = NOW + timedelta(days=4)
    batch = rotating_batch(plan, NEXT)
    for code in batch:
        rotation.quotes[code] = quote(code, NEXT)
    result = runner.refresh_rotation(batch, NEXT)
    assert list(result["per_source"].values()).count("created") == 3
    assert list(result["per_source"].values()).count("refreshed") == 1
    db_session.expire_all()
    assert not plan_common(db_session, rotation.clock.current)["missing"]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"currency": "EUR"}, "identity_mismatch"),
        ({"sharesOutstanding": CHECKS["NFLX.US"]["shares"] + 1}, "sec_shares_mismatch"),
        ({"regularMarketTime": int((NOW - timedelta(days=1)).timestamp())}, "wrong_quote_session"),
        ({"lastSplitDate": int((NOW - timedelta(days=2)).timestamp())}, "split_needs_review"),
        ({"regularMarketPrice": 120.27}, "close_conflict"),
        ({"regularMarketPrice": 120.255}, "close_conflict"),
        ({"regularMarketTime": int(NOW.timestamp())}, "outside_regular_quote"),
    ],
)
def test_rejection_does_not_block_other_rows(db_session, rotation, change, reason):
    rotation.quotes["NFLX.US"].update(change)
    result = runner.refresh_rotation(NAMES[:3], DAY)
    assert result["written"] == 2
    assert _resolve_status(result) == "partial"
    assert result["per_source"]["NFLX.US"] == "rejected:" + reason
    assert db_session.get(ETFInfo, "NFLX.US").us_profile is None
    for code in ("MU.US", "PEP.US"):
        assert db_session.get(ETFInfo, code).market_cap


def test_upstream_failure_stops_without_retry(db_session, rotation):
    rotation.quotes["NFLX.US"] = RuntimeError("do not expose")
    result = runner.refresh_rotation(NAMES[:3], DAY)
    assert result["written"] == 1 and "do not expose" not in str(result)
    assert rotation.called == ["MU", "NFLX"]
    assert result["per_source"]["PEP.US"] == "not_attempted"
    assert _resolve_status(result) == "partial"
    assert db_session.get(ETFInfo, "MU.US").market_cap


def test_closed_day_excess_and_synthetic_fail_closed(db_session, rotation):
    rotation.clock.current = NOW + timedelta(days=1)
    assert runner.refresh_rotation(["MU.US"], DAY + timedelta(days=1))["skipped"]
    rotation.clock.current = NOW
    for codes in (NAMES, ["AAPL.US"], ["BABA.US"], ["MU.US", "MU.US"]):
        with pytest.raises(ValueError):
            runner.refresh_rotation(codes, DAY)
    assert not rotation.called
    db_session.get(InstrumentDailyBar, ("MU.US", DAY)).is_synthetic = True
    db_session.commit()
    result = runner.refresh_rotation(["MU.US"], DAY)
    assert _resolve_status(result) == "failed"
    assert result["per_source"]["MU.US"] == "rejected:missing_daily_close"
    assert not rotation.invalidated


def test_stale_rejections_cannot_pin_every_slot():
    codes = ["AMZN.US", "AMD.US", "COST.US", "CSCO.US", "INTC.US", "ADBE.US"]
    plan = {"missing": NAMES, "quote_times": dict.fromkeys(codes, "2026-12-18T21:00:00Z")}
    batches = [rotating_batch(plan, DAY + timedelta(days=i)) for i in range(16)]
    assert {c for batch in batches for c in batch if c in codes} == set(codes)
    assert all(len(batch) <= 4 for batch in batches)
