"""Daily Digest 聚合层测试（2026-08-03，B2）。

Coverage:
  - 窗口边界计算：report_date 当日 06:30 Asia/Shanghai 收口，前一日
    06:30 起，半开区间。
  - 资讯包：窗口内 importance>=4 限量 40 + importance=3 补齐到 60；
    窗口外 / importance<3 不入选；event_category 分桶。
  - watchlist 包：公开评分榜标的，排除私有自选和仓位，
    逐标的行情/评分/窗口内关联新闻（≤5 条）。
  - 单包异常 → degraded 不中断，其余包正常采集。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# 注册全部 ORM 模型（create_all 需要）：app.models 覆盖大部分，
# favorite/notification/research 等未进 __init__ 的模块单独 import。
import app.models  # noqa: F401
from app.core.database import Base
from app.models import (  # noqa: F401
    etf_scan_log,
    etl,
    favorite,
    listing,
    notification,
    research,
    user_article_state,
)
from app.models.etf import ETFInfo, InstrumentDailyBar
from app.models.favorite import UserFavorite
from app.models.scoring import ETFScore
from app.models.trading import PaperTradeAccount, PaperTradePosition
from app.models.user import User
from app.services.digest.collector import (
    NEWS_TOTAL_LIMIT,
    SHANGHAI,
    DigestDataCollector,
)
from app.services.digest.context import DigestContext
from app.services.news._model_loader import NewsArticle, NewsArticleSymbol

# NewsArticle 须走 _model_loader（app/models/news.py 被同名包遮蔽）
from app.tests.news.evidence_sample import checked_story

REPORT_DATE = date(2026, 8, 3)
# 窗口 [2026-08-01 22:30 UTC, 2026-08-02 22:30 UTC)
WINDOW_START_UTC = datetime(2026, 8, 1, 22, 30)
WINDOW_END_UTC = datetime(2026, 8, 2, 22, 30)


@pytest.fixture
def digest_db():
    """SQLite 内存库（StaticPool），全表建 schema。"""
    engine = create_engine(
        "sqlite:///:memory:",
        echo=False,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)
        engine.dispose()


def _ctx() -> DigestContext:
    start, end = DigestDataCollector.compute_window(REPORT_DATE)
    return DigestContext(report_date=REPORT_DATE, window_start=start, window_end=end)


def _add_article(
    db,
    *,
    source_id: str,
    published_at: datetime,
    importance: int,
    event_category: str = "other",
    title: str | None = None,
) -> NewsArticle:
    row = NewsArticle(
        source="rss",
        source_id=source_id,
        url=f"https://example.com/{source_id}",
        url_hash=f"hash-{source_id}",
        title=title or f"标题-{source_id}",
        language="zh",
        market="US",
        published_at=published_at,
        importance=importance,
        event_category=event_category,
    )
    db.add(checked_story(row))
    return row


# ---------------------------------------------------------------------------
# 窗口边界
# ---------------------------------------------------------------------------


def test_compute_window_boundaries():
    start, end = DigestDataCollector.compute_window(REPORT_DATE)
    assert end == datetime(2026, 8, 3, 6, 30, tzinfo=SHANGHAI)
    assert start == datetime(2026, 8, 2, 6, 30, tzinfo=SHANGHAI)
    assert end - start == timedelta(days=1)
    # tz-aware（Asia/Shanghai = UTC+8）
    assert end.utcoffset() == timedelta(hours=8)


# ---------------------------------------------------------------------------
# 资讯包
# ---------------------------------------------------------------------------


def test_news_window_and_importance_gate(digest_db):
    in_mid = WINDOW_START_UTC + timedelta(hours=6)
    _add_article(digest_db, source_id="h1", published_at=in_mid, importance=5,
                 event_category="central_bank")
    _add_article(digest_db, source_id="h2", published_at=in_mid, importance=4,
                 event_category="geopolitics")
    _add_article(digest_db, source_id="m1", published_at=in_mid, importance=3)
    # 窗口起点恰好 = start（半开区间含起点）
    _add_article(digest_db, source_id="edge", published_at=WINDOW_START_UTC,
                 importance=4, event_category="regulation")
    # 排除：窗口终点（半开不含）、窗口前、importance<3
    _add_article(digest_db, source_id="x-end", published_at=WINDOW_END_UTC, importance=5)
    _add_article(digest_db, source_id="x-before", published_at=WINDOW_START_UTC - timedelta(hours=1), importance=5)
    _add_article(digest_db, source_id="x-low", published_at=in_mid, importance=2)
    digest_db.commit()

    collector = DigestDataCollector(digest_db)
    ctx = _ctx()
    collector._collect_news(ctx)

    assert ctx.news["total"] == 4
    assert len(ctx.news["buckets"]["central_bank"]) == 1
    assert len(ctx.news["buckets"]["geopolitics"]) == 1
    assert len(ctx.news["buckets"]["regulation"]) == 1
    assert len(ctx.news["buckets"]["other"]) == 1  # m1 (importance=3 补齐)
    assert ctx.degraded == []
    assert "【央行】" in ctx.facts["news"]


def test_news_limits_high40_total60(digest_db):
    in_mid = WINDOW_START_UTC + timedelta(hours=6)
    for i in range(45):
        _add_article(digest_db, source_id=f"h{i}", published_at=in_mid, importance=5)
    for i in range(30):
        _add_article(digest_db, source_id=f"m{i}", published_at=in_mid, importance=3)
    digest_db.commit()

    collector = DigestDataCollector(digest_db)
    ctx = _ctx()
    collector._collect_news(ctx)

    assert ctx.news["total"] == NEWS_TOTAL_LIMIT == 60
    # importance>=4 上限 40，其余 20 条由 importance=3 补齐
    high = sum(
        1 for items in ctx.news["buckets"].values() for r in items if r["importance"] >= 4
    )
    mid = sum(
        1 for items in ctx.news["buckets"].values() for r in items if r["importance"] == 3
    )
    assert high == 40
    assert mid == 20


# ---------------------------------------------------------------------------
# watchlist 包
# ---------------------------------------------------------------------------


def _setup_watchlist(db):
    user = User(username="aidan", password_hash="x", role="user")
    db.add(user)
    db.flush()
    db.add(ETFInfo(code="510300.SH", name="沪深300ETF", market="A股"))
    db.add(ETFInfo(code="AAPL.US", name="Apple Inc.", name_zh="苹果", market="US"))
    db.add(
        InstrumentDailyBar(
            etf_code="510300.SH", trade_date=date(2026, 8, 1),
            close=4.123, change_pct=1.25,
        )
    )
    db.add(
        ETFScore(
            etf_code="510300.SH", trade_date=date(2026, 8, 1),
            template_id=1, composite_score=82.5, rank_overall=7,
        )
    )
    db.add(UserFavorite(id="aidan_510300.SH", username="aidan", etf_code="510300.SH"))
    account = PaperTradeAccount(
        user_id=user.id, name="默认账户", initial_balance=10000, cash=5000
    )
    db.add(account)
    db.flush()
    db.add(
        PaperTradePosition(
            account_id=account.id, instrument_code="AAPL.US",
            quantity=10, avg_cost=200.5, unrealized_pnl=150.0,
        )
    )
    # 窗口内关联新闻（510300.SH 2 条 / AAPL.US 1 条）+ 窗口外 1 条
    in_mid = WINDOW_START_UTC + timedelta(hours=3)
    for i in range(2):
        a = _add_article(db, source_id=f"w-sh-{i}", published_at=in_mid, importance=4)
        db.flush()
        db.add(NewsArticleSymbol(article_id=a.id, symbol="510300.SH"))
    a = _add_article(db, source_id="w-us-0", published_at=in_mid, importance=3)
    db.flush()
    db.add(NewsArticleSymbol(article_id=a.id, symbol="AAPL.US"))
    out = _add_article(db, source_id="w-out", published_at=WINDOW_END_UTC + timedelta(hours=2), importance=5)
    db.flush()
    db.add(NewsArticleSymbol(article_id=out.id, symbol="510300.SH"))
    db.commit()


def test_watchlist_uses_public_scores_only(digest_db):
    _setup_watchlist(digest_db)
    collector = DigestDataCollector(digest_db)
    ctx = _ctx()
    # Same-date database template has 82.5/#7. Only the selected snapshot is authoritative.
    ctx.scores = {"cn_a": [{"etf_code": "510300.SH", "trade_date": date(2026, 8, 1),
                            "composite_score": 96.8, "rank_overall": 11}]}
    collector._collect_watchlist(ctx)
    assert ctx.watchlist["codes"] == ["510300.SH"]
    sh = ctx.watchlist["items"][0]
    assert "is_favorite" not in sh and "position" not in sh
    assert sh["bar"]["close"] == pytest.approx(4.123)
    assert sh["score"]["composite_score"] == pytest.approx(96.8)
    assert sh["score"]["rank_overall"] == 1
    assert "A股榜内第 1 名" in ctx.facts["watchlist"]
    assert "82.5" not in ctx.facts["watchlist"]
    assert len(sh["news"]) == 2
    for private in ("aidan", "AAPL.US", "持仓", "自选", "200.5", "浮盈亏"):
        assert private not in str(ctx.facts)


def test_watchlist_never_falls_back_to_private_data(digest_db):
    _setup_watchlist(digest_db)
    collector = DigestDataCollector(digest_db)
    ctx = _ctx()
    collector._collect_watchlist(ctx)
    collector._collect_sentiment(ctx)
    assert ctx.watchlist == {"codes": [], "items": []}
    assert ctx.sentiment == []


# ---------------------------------------------------------------------------
# 单包异常 → degraded 不中断
# ---------------------------------------------------------------------------


def test_single_package_failure_degraded(digest_db, monkeypatch):
    collector = DigestDataCollector(digest_db)

    def _boom(ctx):
        raise RuntimeError("macro exploded")

    monkeypatch.setattr(collector, "_collect_macro", _boom)
    ctx = collector.collect(REPORT_DATE)

    assert "macro" in ctx.degraded
    assert ctx.macro is None
    # 其余包照常采集（空库 → 空数据但不 degraded）
    assert ctx.news is not None and ctx.news["total"] == 0
    assert ctx.watchlist is not None
    assert "news" not in ctx.degraded
    meta = ctx.snapshot_meta()
    assert meta["degraded"] == ["macro"]
    assert meta["package_rows"]["macro"] is None
    assert meta["package_rows"]["news"] == 0


def test_collect_empty_db_all_packages(digest_db):
    """空库冒烟：8 包全部跑通，无 degraded。"""
    ctx = DigestDataCollector(digest_db).collect(REPORT_DATE)
    assert ctx.degraded == []
    assert set(ctx.facts) == {
        "macro", "sector", "scores", "fund_flow",
        "news", "watchlist", "sentiment", "sellside",
    }


def test_sector_returns_render_as_percent_and_spread_as_percentage_points(monkeypatch):
    from app.services.sector_rotation_service import SectorRotationService

    data = {
        "market_avg": {"return_1m": -0.043},
        "sectors": [
            {"sector": "A", "return_1m": -0.0116, "relative_strength_1m": 0.0314},
            *[{"sector": str(i), "return_1m": 0} for i in range(6)],
            {"sector": "B", "return_1m": -0.1043},
        ],
    }
    monkeypatch.setattr(SectorRotationService, "analyze_sectors", lambda *_, **kw: data)
    ctx = _ctx()
    collector = DigestDataCollector(None)
    collector._collect_sector(ctx)
    text = ctx.facts["sector"]
    assert "-4.30%" in text and "A -1.16%" in text and "B -10.43%" in text
    assert "+3.14 个百分点" in text and "+0.00%" in text
    assert "-0.04%" not in text
    data.update(sectors=[], market_avg={"return_1m": 0})
    collector._collect_sector(ctx)
    assert "缺失" in ctx.facts["sector"] and "0.00%" not in ctx.facts["sector"]


def test_digest_sample_time_and_source_boundaries(digest_db):
    from app.services.news.world_feeds import LINK_ONLY_SOURCES

    ctx = _ctx()
    db = digest_db
    collector = DigestDataCollector(db)
    ctx.scores = {"cn_a": [{"etf_code": "510300.SH"}]}
    instant = WINDOW_END_UTC - timedelta(minutes=1)
    original = _add_article(
        db, source_id="original", published_at=instant, importance=4, event_category="product"
    )
    db.flush()
    duplicate = _add_article(db, source_id="duplicate", published_at=instant, importance=5)
    duplicate.duplicate_of = original.id
    restricted = _add_article(db, source_id="restricted", published_at=instant, importance=5)
    restricted.source = next(iter(LINK_ONLY_SOURCES))
    db.flush()
    for item in (original, duplicate, restricted):
        db.add(NewsArticleSymbol(article_id=item.id, symbol="510300.SH"))
    db.commit()

    collector._collect_news(ctx)
    collector._collect_watchlist(ctx)
    for key in ("news", "watchlist"):
        assert "2026-08-03 06:29 北京时间" in ctx.facts[key]
        assert "original" in ctx.facts[key]
        assert "duplicate" not in ctx.facts[key] and "restricted" not in ctx.facts[key]
    assert "【产品】1 条" in ctx.facts["news"] and "仅为样本" in ctx.facts["news"]
    assert ctx.snapshot_meta()["news_sample"] == {
        "timezone": "Asia/Shanghai", "high": 1, "supplement": 0,
    }


def test_news_time_conversion_respects_aware_clock_and_year_boundary():
    from app.services.digest.collector import _render_news_line

    for instant in (
        datetime(2026, 12, 31, 17, 15),
        datetime(2027, 1, 1, 1, 15, tzinfo=SHANGHAI),
    ):
        assert "2027-01-01 01:15 北京时间" in _render_news_line({"published_at": instant})
    assert "发布时间未知" in _render_news_line({})


def test_sellside_metadata_requires_version_known_before_cutoff(digest_db):
    from app.models.research_report import ResearchReport

    before = WINDOW_START_UTC
    cutoff = WINDOW_END_UTC
    for title, day, created, fetched in [
        ("已收录", REPORT_DATE, before, before),
        ("近期", date(2026, 8, 2), before, before),
        ("迟到", REPORT_DATE, cutoff, cutoff),
        ("事后刷新", REPORT_DATE, before, cutoff),
        ("异常时序", REPORT_DATE, cutoff, before),
        ("未来", date(2026, 8, 4), before, before),
        ("过期", date(2026, 8, 1), before, before),
    ]:
        digest_db.add(ResearchReport(
            ts_code="600519.SH", name="标的", org_name="机构", publish_date=day, title=title,
            created_at=created, fetched_at=fetched, summary="未核实结论", key_points=["事后生成"],
        ))
    digest_db.commit()
    ctx = _ctx()
    DigestDataCollector(digest_db)._collect_sellside(ctx)
    assert [row["title"] for row in ctx.sellside] == ["已收录", "近期"]
    assert all(row["report_id"] and "summary" not in row for row in ctx.sellside)
    assert "未读取正文" in ctx.facts["sellside"]
    assert "未核实结论" not in ctx.facts["sellside"]
    assert "事后生成" not in ctx.facts["sellside"]

def test_shanghai_close_only_on_same_bar_date():
    from app.services.digest.collector import _close_relation

    day = "2026-12-30"
    assert "收盘前" in _close_relation(datetime(2026, 12, 30, 3, 26), day)
    assert "同一分钟" in _close_relation(datetime(2026, 12, 30, 7), day)
    assert "收盘后" in _close_relation(datetime(2026, 12, 30, 7, 1), day)
    assert not _close_relation(datetime(2026, 12, 30, 17), day)
    assert not _close_relation(None, day)
