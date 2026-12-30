from contextlib import nullcontext
from datetime import date, timedelta
from unittest.mock import MagicMock

import httpx
import pytest

from app.data.pipelines import research_reports
from app.data.pipelines import sellside_recent as recent
from app.models.etf import ETFInfo
from app.models.research_report import ResearchReport

DAY = date(2026, 12, 30)
ROW = {
    "stockCode": "002558",
    "market": "SHENZHEN",
    "stockName": "示例股份",
    "title": "测试版经营情况",
    "infoCode": "AP202612301833374049",
    "publishDate": "2026-12-29 00:00:00.000",
    "orgSName": "甲机构",
}


@pytest.fixture
def universe(db_session):
    db_session.add(
        ETFInfo(
            code="002558.SZ",
            name=ROW["stockName"],
            market="A股",
            instrument_type="STOCK",
            status="active",
        )
    )
    db_session.commit()
    return db_session


def test_first_seen_is_immutable_and_same_day_replay_is_empty(universe):
    db = universe
    payload = {"data": [ROW, ROW], "hits": 2}
    out = recent.store(db, payload, DAY)
    assert out["written"] == 1 and out["per_source"]["eastmoney"]["inserted_dates"] == {
        "2026-12-29": 1
    }
    item = db.query(ResearchReport).one()
    assert item.ts_code == "002558.SZ" and item.publish_date == DAY - timedelta(days=1)
    before = item.fetched_at
    assert recent.store(db, payload, DAY)["written"] == 0
    db.refresh(item)
    assert item.fetched_at == before and item.summary is None
    out = recent.store(db, {"hits": 1, "data": [dict(ROW, orgSName="乙机构")]}, DAY)
    assert out["written"] == 0 and out["partial_reason"]
    assert db.query(ResearchReport).one().org_name == "甲机构"


def test_exclusion_and_incomplete_page(universe):
    rows = [
        dict(ROW, **patch)
        for patch in (
            {"market": "SHANGHAI"},
            {"stockName": "别名"},
            {"stockCode": "002559"},
            {"infoCode": "../pdf"},
            {"publishDate": "2026-12-28"},
            {"publishDate": "2026-12-31"},
            {"orgSName": ""},
            {"stockCode": "02558"},
            {"title": None},
        )
    ]
    out = recent.store(universe, {"hits": 10, "data": rows}, DAY)
    assert out["written"] == 0 and out["partial_reason"]
    assert out["per_source"]["eastmoney"]["partial_page"]
    assert out["per_source"]["eastmoney"]["exclusion_counts"] == {
        "invalid_record": 6, "name_mismatch": 1, "inactive_or_missing": 2,
    }
    rows = [ROW, dict(ROW, orgSName="乙机构")]
    assert recent.store(universe, {"hits": 2, "data": rows}, DAY)["written"] == 0
    assert recent.store(universe, {"hits": 0, "data": []}, DAY)["written"] == 0
    with pytest.raises(ValueError):
        recent.store(universe, {"hits": 1, "data": []}, DAY)


def test_one_attempt_and_shared_source_cooldown(universe, monkeypatch):
    monkeypatch.setenv("SELLSIDE_RECENT_ENABLED", "1")
    monkeypatch.setattr(recent, "redis_lock", lambda *a, **kw: nullcontext(True))
    state = {}
    client = MagicMock()
    client.exists.side_effect = lambda k: k in state

    def claim(key, value, ex, nx=False):
        if nx and key in state:
            return False
        state[key] = ex
        return True

    client.set.side_effect = claim
    for m in (recent, research_reports):
        monkeypatch.setattr(m, "get_redis_client", lambda: client)
    response = httpx.Response(
        429, headers={"Retry-After": "8100"}, request=httpx.Request("GET", recent.URL)
    )
    get = MagicMock(return_value=response)
    monkeypatch.setattr(recent.httpx, "get", get)
    assert recent.run.__wrapped__()["error"] == "http_429"
    assert state[recent.PAUSE] == 8100
    assert recent.run.__wrapped__()["skip_reason"] == "source_cooldown"
    assert research_reports.ResearchReportsPipeline(universe).run().defer_retry == "source_cooldown"
    del state[recent.PAUSE]
    assert recent.run.__wrapped__()["skip_reason"] == "already_attempted"
    assert get.call_count == 1
