import json
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from redis.exceptions import RedisError
from sqlalchemy.exc import OperationalError

from app.api.deps import get_current_user, get_db
from app.api.v1 import company_atlas as api
from app.models.etf import ETFInfo
from app.services import atlas_profiles as profiles
from scripts.build_atlas_us import build

DAY = date(2026, 12, 31)
CODE = "688200.SH"
ROW = [CODE, "测试股份有限公司", "SSE", "测试业务的开发、研究与生产"]
STOCKS = {CODE: "测试"}
LISTING = {CODE: {"name": "测 试"}}


def make(rows):
    return profiles.records(
        {"fields": list(profiles.FIELDS["stock_company"]), "items": rows}, "stock_company", "SSE"
    )


def test_normalize_duplicates_changes_and_expiry():
    assert not profiles.normalize(LISTING, make([ROW, ROW]), STOCKS, DAY)
    assert not profiles.normalize(LISTING, make([ROW]), {CODE: "换名"}, DAY)
    snapshot = profiles.normalize(LISTING, make([ROW]), STOCKS, DAY)
    assert profiles.cn_entry(CODE, "测试", snapshot[CODE], DAY)["text"] == ROW[-1]
    assert not profiles.cn_entry(CODE, "换名", snapshot[CODE], DAY)
    for offset in (-1, 30):
        assert not profiles.cn_entry(CODE, "测试", snapshot[CODE], DAY + timedelta(days=offset))
    for bad in (None, "bad", "{}", '[1,"bad"]'):
        assert not profiles.cn_entry(CODE, "测试", bad, DAY)
    assert (
        profiles.cn_entry(CODE, "测试", json.dumps(["测试", DAY.isoformat(), "<html>bad"]), DAY)
        is None
    )


@pytest.mark.parametrize(
    "row",
    [
        ROW[:-1] + ["暂无数据"],
        ROW[:-1] + [None],
        ROW[:2] + ["SZSE", ROW[-1]],
        ["123456.BJ", *ROW[1:]],
    ],
)
def test_reject_mismatched_content(row):
    assert profiles.normalize(LISTING, make([row]), STOCKS, DAY) == {}


def test_keep_good_snapshot():
    cache = MagicMock()
    cache.hlen.return_value = 20
    with pytest.raises(ValueError):
        profiles.publish(cache, "SSE", {CODE: "v"}, 10)
    cache.rename.assert_not_called()
    with pytest.raises(ValueError):
        make([ROW] * 4500)
    cache.hlen.side_effect = [0, 1]
    cache.pipeline.return_value.__enter__.return_value.execute.return_value = (1, True)
    assert profiles.publish(cache, "SSE", {CODE: "v"}, 1) == 1
    assert cache.rename.call_args.args[1] == profiles.PREFIX + "SSE"


def test_supplier_stop_on_limit_and_no_leak(monkeypatch):
    from app.core import database

    monkeypatch.setattr(database, "SessionLocal", MagicMock())
    monkeypatch.setattr(
        profiles,
        "get_settings",
        lambda: SimpleNamespace(tushare_token="offline", cache_redis_url="isolated"),
    )
    fetch = MagicMock(side_effect=ValueError("secret fake payload"))
    monkeypatch.setattr(profiles, "_fetch", fetch)
    monkeypatch.setattr(profiles, "get_cache_redis_client", MagicMock())
    monkeypatch.setattr(profiles.time, "sleep", lambda _v: None)
    result = profiles.refresh()
    assert fetch.call_count == 1 and result["failed"] == ["__job__"] and "secret" not in str(result)


def test_us_scope_and_cik():
    link = profiles.us_entry("NVDA.US", "Nvidia")
    assert link["url"].startswith("https://www.wikidata.org/wiki/Q")
    assert not profiles.us_entry("NVDA.US", "Other")
    sample = {"Symbol": "ABC", "Security": "test inc", "CIK": "123"}
    identity = {
        "name": "test",
        "ticker": "ABC",
        "desc": "Test products",
        "firm": "https://www.wikidata.org/entity/Q321",
        "cik": "123",
    }

    def rows(facts, local=None):
        return build([sample], {"ABC.US": ["NYSE", "test"]}, facts, [], local or {})

    assert rows([identity])["ABC.US"]["cik"] == "0000000123"
    subsidiary = identity | {"firm": "http://www.wikidata.org/entity/Q1197548", "chinese": "美光記憶體台灣"}
    assert rows([subsidiary])["ABC.US"]["description"] == "Test products"
    assert rows([identity | {"chinese": "公司"}])["ABC.US"]["description"] == "Test products"
    assert not rows([identity, identity])
    assert not rows([identity | {"cik": "345"}])
    assert not rows([identity], {"ABC": {"cik": "0000000001"}})
    assert not rows([identity | {"name": "wrong"}])


@pytest.fixture
def db_session():
    # TestClient runs endpoints on its own worker thread.
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import StaticPool

    from app.core.database import Base

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            yield session
    finally:
        engine.dispose()


@pytest.fixture
def api_client(db_session):
    app = FastAPI()
    app.include_router(api.router, prefix="/company-atlas")
    app.dependency_overrides[get_db] = lambda: db_session
    with TestClient(app) as client:
        assert client.get("/company-atlas/" + CODE).status_code in (401, 403)
        app.dependency_overrides[get_current_user] = lambda: {"role": "user"}
        yield client


@pytest.mark.parametrize(
    "code,kind,market,status",
    [
        ("510300.SH", "ETF", "A股", "active"),
        ("830000.BJ", "STOCK", "A股", "active"),
        ("ABC.US", "STOCK", "US", "delisted"),
        ("BTC.US", "CRYPTO", "CRYPTO", "active"),
        ("AAPL.US", "STOCK", "A股", "active"),
    ],
)
def test_read_scope(db_session, api_client, code, kind, market, status):
    db_session.add(
        ETFInfo(code=code, name="测试", market=market, instrument_type=kind, status=status)
    )
    db_session.flush()
    assert api_client.get("/company-atlas/" + code).status_code == 404


def test_timed_out_leads_do_not_hide_profiles(api_client, db_session, monkeypatch):
    db_session.add(
        ETFInfo(code=CODE, name="测试", market="A股", instrument_type="STOCK", status="active")
    )
    db_session.flush()
    monkeypatch.setattr(
        profiles, "get_settings", lambda: SimpleNamespace(cache_redis_url="isolated")
    )
    monkeypatch.setattr(profiles, "get_cache_redis_client", MagicMock(side_effect=RedisError()))
    monkeypatch.setattr(
        api,
        "signals",
        MagicMock(side_effect=OperationalError("", {}, SimpleNamespace(pgcode="57014"))),
    )
    result = api_client.get("/company-atlas/" + CODE)
    assert result.status_code == 200
    assert result.headers["cache-control"] == "private, no-store"
    data = result.json()
    assert data["signals_status"] == "timeout" and data["business"] is None
    assert data["code"] == CODE and data["depth"] == []


def test_browse_no_provider(api_client, db_session, monkeypatch):
    db_session.add(
        ETFInfo(
            code="NVDA.US", name="Nvidia", market="US", instrument_type="STOCK", status="active"
        )
    )
    db_session.flush()
    fetch = MagicMock(side_effect=AssertionError)
    monkeypatch.setattr(profiles, "_fetch", fetch)
    result = api_client.get("/company-atlas/NVDA.US")
    assert result.status_code == 200 and result.json()["business"]["label"].startswith("Wikidata")
    assert result.json()["signals_status"] == "ok"
    fetch.assert_not_called()


def test_secondary_cik_does_not_merge_share_classes():
    roster = [{"Symbol": name, "Security": "Alpha Inc", "CIK": "8"} for name in ("AAA", "BBB")]
    rows = [
        {
            "cik": "0000000008",
            "name": "Alpha",
            "firm": "http://www.wikidata.org/entity/Q123",
            "desc": "Example public profile",
        }
    ]
    directory = {"AAA.US": ["NYSE", "Alpha Inc"]}
    assert build(roster, directory, [], [], {}, rows) == {}
    assert build(roster[:1], directory, [], [], {}, rows)["AAA.US"]["id"] == "Q123"
    assert build(roster[:1], directory, [], [], {}, rows + rows) == {}


def test_atlas_assets_support_private_profiles_only_as_labels():
    for code, row in profiles.US["items"].items():
        assert len(row["cik"]) == 10 and row["cik"].isdecimal()
        assert row["id"].startswith("Q") and row["id"][1:].isdecimal()
        assert profiles.us_entry(code, row["name"])["label"].startswith("Wikidata")
        assert not profiles.us_entry(code, "wrong issuer")
