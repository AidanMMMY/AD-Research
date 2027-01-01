from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event

from app.api.deps import get_current_user, get_db
from app.api.v1 import ai_chain as api
from app.models.fund_flow import SectorFundFlow
from app.services.news import ai_chain
from app.services.news._model_loader import NewsArticle
from app.tests.news.evidence_sample import checked_story

END = datetime(2026, 12, 30, 12, tzinfo=UTC)
CUT = END.replace(tzinfo=None)


def _row(idx, title, hours=1, **extra):
    return NewsArticle(
        id=idx,
        title=title,
        source_id=str(idx),
        source=extra.pop("source", "wire"),
        url=extra.pop("url", f"https://example.org/stories/{idx}"),
        url_hash=str(idx),
        published_at=CUT - timedelta(hours=hours),
        fetched_at=extra.pop("fetched_at", CUT - timedelta(minutes=1)),
        **extra,
    )


@pytest.mark.parametrize(
    "title",
    [
        "AI 环境安装教程",
        "AI 带来了哪些变化？",
        "油价上涨，普通家庭如何节约开支",
        "Taiwan's new power play",
        "AI is the power of teamwork",
        "WAIFU review",
        "AI in retail",
        "How to set up a basic service with HTTP",
        "ASIC launches legal action",
        "某公司全年营业收入与在手订单增长",
        "Data analysis for business",
    ],
)
def test_headline_needs_a_component(title):
    assert ai_chain._classify(title)[0] == {}


@pytest.mark.parametrize(
    "title,expected,event_name",
    [
        ("AI 芯片和晶圆测试设备扩产", {"chips", "fabrication"}, "建设或扩产线索"),
        ("HBM4 demand rises", {"fabrication"}, "需求或产能线索"),
        ("AI lifts demand for on-site power", {"power"}, "需求或产能线索"),
        ("AI 服务器光模块订单推迟", {"network", "datacenter"}, "风险或反例"),
        ("电网接入受限，数据中心交付推迟", {"power", "datacenter"}, "风险或反例"),
        ("AI智能体商业化：大模型拟签订合同", {"applications", "cloud"}, "规划或预期"),
        ("公司否认获得液冷服务器订单", {"datacenter"}, "说法待核"),
        ("公司尚未签订高带宽内存订单", {"fabrication"}, "风险或反例"),
        ("AI data center power supply deal", {"datacenter", "power"}, "订单或签约线索"),
        ("低延迟光通信技术", {"network"}, "仅标题线索"),
    ],
)
def test_title_evidence(title, expected, event_name):
    hits, _, event = ai_chain._classify(title)
    assert set(hits) == expected and event == event_name
    assert all(term in title for term in hits.values())


def test_half_open_missing_and_overlap(db_session):
    db_session.add_all(
        [
            checked_story(_row(1, "HBM3E 需求增长", 24)),
            _row(
                2,
                "AI 服务器中标，光模块扩产",
                source="cls",
                summary="excerpt",
                ai_cleanup_status="failed",
                full_content="noise",
            ),
            _row(3, "芯片设计公司", 168, url="javascript:alert(1)"),
            _row(4, "电力需求", 0),
            _row(5, "AI 智能体", duplicate_of=1),
            _row(6, "AI 软件", title_zh="AI 芯片"),
            _row(7, "晶圆封装", fetched_at=CUT),
            _row(8, "AI 数据中心", 169),
        ]
    )
    db_session.flush()
    report = ai_chain.industry_chain(db_session, "24h", END)
    segments = {s["key"]: s for s in report["segments"]}
    assert report["unique_count"] == 2 and report["merged_count"] == 0
    assert report["start_at"] == (END - timedelta(days=1)).isoformat()
    assert report["end_at"] == END.isoformat() and not report["limited"]
    assert len(segments) == 7 and sum(s["count"] for s in segments.values()) == 3
    hardware = segments["fabrication"]["items"][0]
    assert hardware["scope"] == "adjacent" and hardware["text_state"] == "full"
    assert hardware["published_at"] == report["start_at"]
    network = segments["network"]["items"][0]
    assert set(network["segments"]) == {"network", "datacenter"}
    assert network["text_state"] == "excerpt" and network["source_name"] == "财联社"
    assert "full_content" not in network and "summary" not in network
    assert segments["datacenter"]["direct_count"] == 1
    assert segments["cloud"]["count"] == segments["cloud"]["source_count"] == 0
    week = ai_chain.industry_chain(db_session, "7d", END)
    assert week["unique_count"] == 3 and week["market_dates"] == []
    story = week["segments"][0]["items"][0]
    assert story["url"] is None and story["text_state"] == "title"
    assert not db_session.dirty and not db_session.new


def test_duplicate_title_tracking_url_and_distinct_claims(db_session):
    db_session.add_all(
        [
            _row(1, "HBM 营收 +1.5%", source="mirror"),
            _row(2, "ＨＢＭ   营收 +1.5%"),
            _row(3, "HBM 营收 -1.5%"),
            _row(4, "HBM 营收 +15%"),
            _row(5, "云计算需求增长", url="https://example.org/a?id=6&utm_source=test"),
            _row(6, "云计算需求上调", url="https://example.org/a?id=6"),
            _row(7, "云计算需求下滑", url="https://example.org/a?id=7"),
        ]
    )
    db_session.flush()
    report = ai_chain.industry_chain(db_session, "24h", END)
    assert report["unique_count"] == 5 and report["merged_count"] == 2
    fab = report["segments"][1]
    assert fab["source_count"] == 1 and fab["count"] == 3
    assert {r["id"]: r["merged_count"] for r in fab["items"]} == {2: 1, 3: 0, 4: 0}
    assert {s["id"] for s in report["segments"][5]["items"]} == {6, 7}


def test_market_exact_name_type_asof_and_missing(db_session):
    days = [date(2026, 12, n) for n in (23, 24, 25, 28, 29, 30)]

    def flow(day, kind, name, value, stamp=END - timedelta(seconds=1)):
        return SectorFundFlow(
            sector_name=name,
            sector_type=kind,
            trade_date=day,
            main_net_inflow=value,
            fetched_at=stamp,
        )

    for day in days:
        db_session.add(flow(day, "行业", "数字芯片设计", -(10**8)))
        db_session.add(flow(day, "概念", "数字芯片设计", 88 * 10**8))
        db_session.add(flow(day, "概念", "高带宽内存", None if day == days[-1] else 10**8))
    db_session.add(flow(days[-1], "概念", "数据中心", 0))
    db_session.add(flow(days[-1], "行业", "电网设备", 10**8, END))
    db_session.add(flow(days[-1] + timedelta(days=1), "概念", "云计算", 10**8))
    db_session.flush()
    report = ai_chain.industry_chain(db_session, "24h", END)
    assert report["market_dates"] == [d.isoformat() for d in days[1:]]
    by_name = {m["name"]: m for s in report["segments"] for m in s["markets"]}
    assert (
        by_name["数字芯片设计"]["net_yi"] == -1 and by_name["数字芯片设计"]["five_day_net_yi"] == -5
    )
    assert by_name["高带宽内存"]["net_yi"] is None and by_name["高带宽内存"]["days"] == 4
    assert by_name["高带宽内存"]["five_day_net_yi"] is None
    assert by_name["数据中心"]["net_yi"] == 0 and by_name["数据中心"]["five_day_net_yi"] is None
    assert by_name["电网设备"]["net_yi"] is None and by_name["云计算"]["net_yi"] is None


def test_bounded_projection_and_query_count(db_session, monkeypatch):
    db_session.add_all([_row(i, f"数据中心项目 {i}") for i in range(1, 30)])
    db_session.flush()
    statements = []
    connection = db_session.connection()

    def capture(_conn, _cursor, stmt, *_args):
        statements.append(stmt.lower())

    event.listen(connection, "before_cursor_execute", capture)
    monkeypatch.setattr(ai_chain, "_MAX_ROWS", 20)
    try:
        result = ai_chain.industry_chain(db_session, "24h", END)
    finally:
        event.remove(connection, "before_cursor_execute", capture)
    assert result["limited"] and result["unique_count"] == 20
    assert len(result["segments"][3]["items"]) == 12
    assert len(statements) == 4 and all(stmt.startswith("select") for stmt in statements)
    assert "full_content" not in statements[0] and "body" not in statements[0]


def test_auth_validation_and_cache(monkeypatch):
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1/ai-chain")
    db = object()

    class Session:
        def get_bind(self):
            return db

    app.dependency_overrides[get_db] = Session
    calls = []

    def read(_db, window):
        calls.append(window)
        return {"window": window}

    monkeypatch.setattr(api, "_latest", {})
    monkeypatch.setattr(api, "industry_chain", read)
    client = TestClient(app)
    url = "/api/v1/ai-chain"
    assert client.get(url).status_code == 401
    app.dependency_overrides[get_current_user] = lambda: object()
    assert client.get(url + "?window=30d").status_code == 422
    assert client.get(url).json() == {"window": "24h"}
    assert client.get(url + "?window=24h").headers["Cache-Control"] == "private, no-store"
    assert client.get(url + "?window=7d").json() == {"window": "7d"}
    del app.dependency_overrides[get_current_user]
    assert client.get(url).status_code == 401
    assert calls == ["24h", "7d"]
