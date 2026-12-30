from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from app.models.etf import ETFInfo, InstrumentDailyBar
from app.schemas.etf import ETFFilterParams
from app.services.etf_service import ETFService
from app.services.us_profile import ADS, INSTRUMENTS, apply_batch, verify
from app.services.venues import venue

NOW = datetime(2026, 12, 28, 15, 55, tzinfo=UTC)


def quote(code="AAPL.US", **changes):
    data = INSTRUMENTS[code]
    return {
        "symbol": code.split(".")[0],
        "longName": data["name"],
        "exchange": "NMS" if data["venue"] == "NASDAQ" else "NYQ",
        "quoteType": "EQUITY",
        "currency": "USD",
        "regularMarketTime": int(NOW.timestamp()) - 12,
        "regularMarketPrice": 200.01,
        "marketCap": 3_000_000_000_000,
        "sharesOutstanding": 15_000_000_000,
    } | changes


@pytest.mark.parametrize(
    "change",
    [
        {"symbol": "GOOG"},
        {"longName": "Another Inc."},
        {"currency": "CAD"},
        {"quoteType": "ETF"},
        {"exchange": "NYQ"},
        {"marketCap": None},
        {"marketCap": -1},
        {"marketCap": 3_000_000},
        {"regularMarketPrice": float("nan")},
        {"regularMarketPrice": 49},
        {"sharesOutstanding": None},
        {"sharesOutstanding": 0},
        {"regularMarketTime": int(NOW.timestamp()) + 1},
        {"regularMarketTime": int((NOW - timedelta(days=3)).timestamp())},
        {"regularMarketTime": int((NOW - timedelta(days=6)).timestamp())},
    ],
)
def test_bad_quotes_are_rejected(change):
    with pytest.raises(ValueError):
        verify("AAPL.US", quote(**change), NOW)


def test_directory_and_unknown_class():
    assert len(ADS) == 12
    with pytest.raises(ValueError, match="refresh_directory"):
        verify("AAPL.US", quote(), NOW + timedelta(days=32))
    with pytest.raises(ValueError, match="unreviewed_directory"):
        verify("GOOG.US", quote(), NOW)


@pytest.fixture
def stock(db_session):
    row = ETFInfo(
        code="AAPL.US", name="Apple", market="US", instrument_type="STOCK", currency="USD"
    )
    db_session.add(row)
    db_session.flush()
    return row


def test_profile_in_library_and_detail(db_session, stock, monkeypatch):
    cache = {}
    monkeypatch.setattr("app.services.etf_service.cache_get", cache.get)
    monkeypatch.setattr(
        "app.services.etf_service.cache_set", lambda k, v, ttl: cache.update({k: v})
    )
    db_session.add(
        ETFInfo(code="ZZZ.US", name="Z", market="US", instrument_type="STOCK", currency="USD")
    )
    assert apply_batch(db_session, {stock.code: quote()}, NOW)[stock.code] == "updated"
    db_session.flush()
    assert apply_batch(db_session, {stock.code: quote()}, NOW)[stock.code] == "no_newer_quote"
    db_session.expire_all()
    svc = ETFService(db_session)
    for quotes in [False, True]:
        params = ETFFilterParams(min_fund_size=1, with_quotes=quotes)
        result = svc.list_etfs(params)
        assert result.total == 1
        item = result.items[0]
        assert item == svc.list_etfs(params).items[0]
        assert item.market_cap == 3_000_000_000_000
        assert item.fund_size is None
        assert item.us_profile.shares_outstanding == 15_000_000_000
        assert item.us_profile.quote_at == NOW - timedelta(seconds=12)
        assert item.us_profile.observed_at == NOW
        assert svc.get_etf(stock.code).us_profile == item.us_profile
    assert svc.list_etfs(ETFFilterParams(sort="size")).items[0].code == stock.code
    assert db_session.query(InstrumentDailyBar).count() == 0


def test_no_overwrite(db_session, stock):
    stock.market_cap = 100
    db_session.flush()
    with pytest.raises(ValueError, match="unmanaged_cap"):
        apply_batch(db_session, {stock.code: quote()}, NOW)
    assert stock.market_cap == 100
    stock.name = "New issuer"
    db_session.flush()
    with pytest.raises(ValueError, match="unverified_existing"):
        apply_batch(db_session, {stock.code: quote()}, NOW)


def test_ads_admission(db_session: Session, monkeypatch):
    batch = {code: quote(code) for code in ["ARM.US", "BABA.US", "PDD.US"]}
    with pytest.raises(ValueError, match="separate_admission"):
        apply_batch(db_session, batch, NOW)
    apply_batch(db_session, batch, NOW, admit_ads=True)
    db_session.flush()
    for code in batch:
        item = db_session.get(ETFInfo, code)
        assert item.market_cap is None and item.fund_size is None
        assert item.us_profile["shares_outstanding"] is None
        assert venue(item) == (INSTRUMENTS[code]["venue"], "2026-12-24")
        item.created_at = NOW.replace(tzinfo=None)
    db_session.flush()
    assert set(apply_batch(db_session, batch, NOW, admit_ads=True).values()) == {
        "already_listed_untouched"
    }
    with pytest.raises(ValueError, match="hourly_admission"):
        apply_batch(db_session, {"NIO.US": quote("NIO.US")}, NOW, admit_ads=True)
    with pytest.raises(ValueError, match="batch_limit"):
        apply_batch(db_session, {**batch, "NIO.US": quote("NIO.US")}, NOW, admit_ads=True)


def test_reviewed_common_stocks_accept_only_matching_local_short_name(db_session):
    from app.services.venues import STOCKS

    common = sorted(code for code, item in INSTRUMENTS.items() if item["kind"] == "COMMON")
    assert {"AMZN.US", "ADBE.US", "COST.US", "AMD.US", "JNJ.US"}.issubset(common)
    for code in common:
        row = ETFInfo(
            code=code, name=STOCKS[code][1], market="US", instrument_type="STOCK", currency="USD"
        )
        db_session.add(row)
        db_session.flush()
        assert apply_batch(db_session, {code: quote(code)}, NOW)[code] == "updated"
        assert row.us_profile["issuer"] == INSTRUMENTS[code]["name"]
        assert row.us_profile["kind"] == "COMMON"
    assert not db_session.query(InstrumentDailyBar).count()


@pytest.mark.parametrize(
    "change",
    [{"security": "Amazon.com, Inc. - Preferred Stock"}, {"name": "Amazon"}, {"venue": "NYSE"}],
)
def test_reject_class_or_listing_directory_mismatch(monkeypatch, change):
    from app.services.us_profile import eligible

    monkeypatch.setitem(INSTRUMENTS, "AMZN.US", INSTRUMENTS["AMZN.US"] | change)
    with pytest.raises(ValueError, match="unreviewed_directory"):
        eligible("AMZN.US", NOW)


def test_plan_excludes_ads_unmanaged_and_existing_profiles(db_session, stock):
    from app.services.us_profile import plan_common

    planned = plan_common(db_session, NOW)
    assert planned["next_missing_batch"] == [stock.code]
    assert not ADS.intersection(planned["blocked"])
    apply_batch(db_session, {stock.code: quote()}, NOW)
    db_session.flush()
    after = plan_common(db_session, NOW)
    assert after["next_missing_batch"] == []
    assert list(after["quote_times"]) == [stock.code]
    stock.us_profile = stock.us_profile | {"issuer": "Former Inc."}
    db_session.flush()
    assert stock.code in plan_common(db_session, NOW)["blocked"]
    with pytest.raises(ValueError, match="unverified_prior_profile"):
        apply_batch(db_session, {stock.code: quote()}, NOW)


def test_rotation_bounds_and_exclusions():
    from app.services.us_profile import CORE, INSTRUMENTS, rotating_batch

    plan = {"missing": list(INSTRUMENTS), "quote_times": {}}
    visited = set()
    for i in range(28):
        batch = rotating_batch(plan, NOW.date() + timedelta(days=i))
        assert len(set(batch)) == len(batch) <= 4
        visited.update(batch)
    assert visited == set(INSTRUMENTS) - set(CORE) - ADS
    assert rotating_batch({"missing": [], "quote_times": {}}, NOW.date()) == []
