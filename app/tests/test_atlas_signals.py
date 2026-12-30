"""Isolated company lead regression tests. All articles are synthetic."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import event

from app.models.etf import ETFInfo
from app.services.atlas_signals import signals
from app.services.news._model_loader import NewsArticle, NewsArticleSymbol
from app.services.news.world_feeds import LINK_ONLY_SOURCES

_SH = "600779.SH"
_BASE = datetime(2025, 1, 1)


def _stock(db, code=_SH, name="水井坊", **kwargs):
    db.add(
        ETFInfo(
            code=code,
            name=name,
            instrument_type="STOCK",
            market="US" if code.endswith(".US") else "A股",
            **kwargs,
        )
    )


def _article(db, n, title, code=_SH, kind="title", **kwargs):
    article = NewsArticle(
        id=n,
        title=title,
        source=kwargs.pop("source", "test"),
        source_id=str(n),
        url=kwargs.pop("url", f"https://example.org/{n}"),
        url_hash=str(n),
        published_at=kwargs.pop("published_at", _BASE + timedelta(minutes=n)),
        **kwargs,
    )
    article.symbols.append(NewsArticleSymbol(symbol=code, match_type=kind))
    db.add(article)


def test_original_association_and_public_fields(db_session):
    db = db_session
    _stock(db)
    _article(db, 1, "水井坊：发布年度报告", author="private")
    _article(db, 2, "白酒回款调查", body="水井坊披露年度报告", translated_zh="private")
    _article(db, 3, "样本达到600779个")
    _article(db, 4, "其他企业", title_zh="水井坊披露业绩")
    _article(db, 5, "水井坊发布会，扫码进群")
    _article(db, 6, "水井坊股份回购", duplicate_of=1)
    _article(db, 7, "水井坊股价上涨", source=next(iter(LINK_ONLY_SOURCES)))
    _article(db, 8, "水井坊拟分红", published_at=datetime(2100, 1, 1))
    _article(
        db, 9, "水井坊股东大会", source="cninfo", engagement={"extra": {"stock_code": "600519"}}
    )
    _article(
        db,
        10,
        "关于召开股东大会的公告",
        source="cninfo",
        engagement={"extra": {"stock_code": "600779"}},
    )
    db.flush()
    rows = signals(db, _SH, "水井坊")
    assert [r["id"] for r in rows] == [10, 2, 1]
    assert [r["basis"] for r in rows] == [
        "公告标注证券代码",
        "原文开头提及公司名称",
        "原题提及公司名称",
    ]
    assert rows[-1] == {
        "id": 1,
        "title": "水井坊：发布年度报告",
        "source": "test",
        "basis": "原题提及公司名称",
        "date": "2025-01-01T00:01:00+00:00",
    }
    assert signals(db, _SH, "其他公司") == []


def test_us_word_and_stale_association_are_not_identity(db_session):
    db = db_session
    _stock(db, "ALL.US", "Allstate Corp")
    _stock(db, "MSFT.US", "Microsoft Corporation", name_zh="微软")
    _stock(db, "INTC.US", "Wrong Issuer Inc.")
    _article(db, 1, "ALL ABOUT THE ARMY", "ALL.US", kind="us_explicit")
    _article(db, 2, "$ALL announces dividend", "ALL.US")
    _article(db, 3, "MSFT in an unmarked list", "MSFT.US")
    _article(db, 4, "Microsoft announces dividend", "MSFT.US")
    _article(db, 5, "Intel shares rally $INTC", "INTC.US", kind="us_explicit")
    _article(db, 6, "Join our Telegram $ALL", "ALL.US")
    _article(db, 7, "Trending $ALL $ABC $DEF $GHI $JKL", "ALL.US")
    db.flush()
    assert [r["id"] for r in signals(db, "ALL.US", "Allstate Corp")] == [2]
    assert [r["id"] for r in signals(db, "MSFT.US", "微软")] == [4]
    assert signals(db, "INTC.US", "Wrong Issuer Inc.") == []


def test_sz_name_and_market_boundaries(db_session):
    db = db_session
    _stock(db, "300024.SZ", "机器人")
    _article(db, 1, "机器人产业高速发展", "300024.SZ")
    _article(db, 2, "机器人股东大会", "300024.SZ")
    _article(db, 3, "300024.SH 公告", "300024.SZ")
    _article(db, 4, "300024.SZ 公告", "300024.SZ")
    _article(db, 5, "人形机器人发布会", "300024.SZ")
    _article(db, 6, "机器人：制造业的增长点", "300024.SZ")
    db.flush()
    assert [r["id"] for r in signals(db, "300024.SZ", "机器人")] == [4, 2]
    assert signals(db, "300024.SH", "机器人") == []


def test_syndication_and_tracking_are_not_new_evidence(db_session):
    db = db_session
    _stock(db)
    _article(db, 1, "水井坊营收 +1.5%")
    _article(db, 2, "水井坊营收  +1.5%", source="another")
    _article(db, 3, "水井坊营收 -1.5%")
    _article(db, 4, "水井坊披露公告", url="https://example.org/a?utm_source=feed")
    _article(db, 5, "水井坊公告", url="https://example.org/a")
    _article(db, 6, "水井坊分红", body="文" * 200, content_hash="a")
    _article(db, 7, "水井坊分红情况", body="文" * 200, content_hash="a")
    db.flush()
    assert [r["id"] for r in signals(db, _SH, "水井坊")] == [7, 5, 3, 2]


def test_watermark_and_single_bounded_lookup_in_publication_order(db_session):
    db = db_session
    _stock(db)
    _article(db, 1, "水井坊公告，晚发布的旧关联", published_at=_BASE + timedelta(days=2))
    for i in range(2, 98):
        _article(db, i, f"水井坊公告第{i}期", published_at=_BASE + timedelta(minutes=100 - i))
    db.flush()
    statements = []
    event.listen(
        db.get_bind(),
        "before_cursor_execute",
        lambda conn, cur, stmt, *args: statements.append(stmt),
    )
    rows = signals(db, _SH, "水井坊")
    assert [r["id"] for r in rows] == [2, 3, 4, 5, 6, 7]
    assert datetime.fromisoformat(rows[0]["date"]).tzinfo == UTC
    assert len(statements) == 2
    assert "max(news_article.id)" in statements[0].lower()
    assert "BETWEEN" in statements[1] and "LIMIT" in statements[1]
    assert "max(news_article.id)" not in statements[1].lower()


def test_no_unbounded_history_for_sparse_security(db_session):
    _stock(db_session)
    _article(db_session, 1, "水井坊公告")
    _article(db_session, 100005, "没有公司证据")
    db_session.flush()
    assert signals(db_session, _SH, "水井坊") == []


def test_recent_range_includes_first_id_but_not_concurrent_inserts(db_session, monkeypatch):
    _stock(db_session)
    assert signals(db_session, _SH, "水井坊") == []
    for article_id in (1, 2, 100001, 100002):
        _article(db_session, article_id, f"水井坊公告第{article_id}期")
    db_session.flush()
    # Simulate an article arriving after reading the max ID but before fetching the links.
    monkeypatch.setattr(db_session, "scalar", lambda statement: 100001)
    assert [row["id"] for row in signals(db_session, _SH, "水井坊")] == [100001, 2]
