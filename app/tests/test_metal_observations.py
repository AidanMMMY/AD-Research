from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.api.v1.metal import router
from app.models.futures import FuturesDailyBar
from app.services.metal_observations import evidence, prepare, record

DAY = date(2026, 12, 30)
CU = {
    "symbol": "CU",
    "exchange": "SHFE",
    "trade_date": "20261230",
    "fut_name": "铜",
    "warehouse": "A",
    "vol": 20,
    "vol_chg": -1,
    "pre_vol": 21,
    "unit": "吨",
}
Q = {
    "ts_code": "CU2702.SHF",
    "trade_date": "20261230",
    "open": 5,
    "high": 6,
    "low": 3,
    "close": 4,
    "settle": 5,
    "pre_settle": None,
    "vol": 200,
    "oi": 11,
    "amount": None,
}
M = {"ts_code": "CU.SHF", "trade_date": "20261230", "mapping_ts_code": "CU2703.SHF"}


def test_no_bonded_grade_borrowing_or_main_imputation(db_session):
    db = db_session
    db.add(
        FuturesDailyBar(code="CU0", trade_date=DAY, close=4, settle=5, volume=200, open_interest=11)
    )
    datasets = {
        "fut_wsr": [CU, dict(CU, fut_name="铜(BC)", vol=999)],
        "fut_mapping": [M, dict(M, ts_code="CUL.SHF")],
        "fut_daily": [
            Q,
            dict(Q, ts_code="CU.SHF"),
            dict(Q, ts_code="CU_TAS2702.SHF"),
            dict(Q, ts_code="CU2703.SHF", close=6),
        ],
    }
    counts = record(db, DAY, datasets)
    assert counts["CU0.fut_daily"] == 2
    assert record(db, DAY, datasets)["CU0.fut_daily"] == "unchanged"
    v = evidence(db, "CU0", DAY)
    assert v["matched"] == ["CU2702.SHF"] and v["mapped"] == "CU2703.SHF"
    assert v["warrants"]["tonnes"] == 20 and v["warrants"]["count"] == 1
    assert not evidence(db, "AL0", DAY)["sources"]
    assert not evidence(db, "CU0", DAY + timedelta(days=1))["sources"]
    assert evidence(db, "CU0", DAY + timedelta(days=1))["previous"] == DAY
    assert evidence(db, "CU0", DAY - timedelta(days=1))["previous"] is None
    record(db, DAY, {"fut_wsr": [dict(CU, vol=19, vol_chg=-2)]})
    new = evidence(db, "CU0", DAY)
    assert new["warrants"]["tonnes"] == 19
    assert new["sources"]["fut_wsr"]["versions"] == 2


@pytest.mark.parametrize(
    "api,rows",
    [
        ("fut_wsr", [CU, CU]),
        ("fut_wsr", [dict(CU, unit="手")]),
        ("fut_wsr", [dict(CU, warehouse="合计")]),
        ("fut_wsr", [dict(CU, vol_chg=2)]),
        ("fut_daily", [dict(Q, trade_date="20261229")]),
        ("fut_daily", [dict(Q, high=2)]),
        ("fut_daily", [dict(Q, oi=-1)]),
        ("fut_mapping", [dict(M, mapping_ts_code="AL2702.SHF")]),
        ("fut_mapping", [dict(M, mapping_ts_code="CU2402.SHF")]),
    ],
)
def test_scope_and_quality(api, rows):
    with pytest.raises(ValueError):
        prepare("CU0", DAY, api, rows)


def test_read_authentication():
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = lambda: None
    with TestClient(app) as client:
        assert client.get("/evidence/CU0?trade_date=2026-12-30").status_code == 401
        app.dependency_overrides[get_current_user] = lambda: object()
        assert client.get("/evidence/BC0?trade_date=2026-12-30").status_code == 422


def test_collector_honors_limits(monkeypatch):
    from unittest.mock import MagicMock

    from app.scheduler_jobs import metals

    engine = MagicMock()
    db = engine.return_value.__enter__.return_value
    db.scalars.return_value = ["CU0"]
    db.execute.return_value = []
    monkeypatch.setattr(metals, "SessionLocal", engine)
    settings = MagicMock()
    settings.tushare_token = "test"
    monkeypatch.setattr(metals, "get_settings", lambda: settings)
    fake = MagicMock(side_effect=metals.ArchiveSourceError("rate:fut_daily:429", 4000))
    monkeypatch.setattr(metals, "_post", fake)
    gate = MagicMock()
    monkeypatch.setattr(metals, "get_redis_client", lambda: gate)
    assert metals.collect(DAY)["fut_daily"].startswith("rate:")
    assert fake.call_count == 1
    gate.setex.assert_called_once_with("shfe_supplement:cooldown", 4000, "1")
