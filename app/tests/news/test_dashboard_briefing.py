from datetime import UTC, datetime, timedelta

from app.services.news._model_loader import NewsArticle, NewsArticleSymbol
from app.services.news.briefing import dashboard_briefing

NOW = datetime(2026, 12, 25, 3, tzinfo=UTC)


def story(idx, title, hours=0, **kwargs):
    return NewsArticle(
        id=idx,
        title=title,
        source=kwargs.pop("source", "press"),
        source_id=str(idx),
        url=f"https://example.org/{idx}",
        url_hash=str(idx),
        published_at=NOW.replace(tzinfo=None) - timedelta(hours=hours),
        **kwargs,
    )


def test_briefing_keeps_ratings_separate(db_session):
    db_session.add_all(
        [
            story(1, "最新标题"),
            story(2, "业绩预告", hours=3, importance=3),
            story(3, "公司宣布回购股份", source="b"),
            story(4, "业绩预告！"),
            story(5, "最新财报", importance=1),
            story(6, "传闻拟收购？"),
            story(7, "昨天的新闻", hours=25, importance=5),
            story(8, "未来的新闻", hours=-1),
            story(9, "重复记录", duplicate_of=1),
        ]
    )
    db_session.flush()
    db_session.add(NewsArticleSymbol(article_id=3, symbol="TEST"))
    db_session.flush()
    items = dashboard_briefing(db_session, NOW)["items"]
    assert [i["id"] for i in items[:2]] == [2, 3]
    assert [i["kind"] for i in items] == ["rated", "hint", "latest", "latest", "latest"]
    assert items[1]["topic"] == "公司行动"
    assert items[1]["symbols"] == ["TEST"]
    assert {i["id"] for i in items} == {1, 2, 3, 5, 6}
    assert db_session.get(NewsArticle, 3).importance is None
    assert not db_session.dirty


def test_one_publisher_still_fills_feed_without_generated_ratings(db_session):
    db_session.add_all([story(i, f"公司{i}披露净利润") for i in range(1, 25)])
    db_session.flush()
    items = dashboard_briefing(db_session, NOW)["items"]
    assert len(items) == len({item["id"] for item in items}) == 16
    assert [item["kind"] for item in items] == ["hint"] * 2 + ["latest"] * 14
    assert items[0]["id"] == 24
    assert all(item["topic"] is None for item in items[2:])


def test_dashboard_100_distinct_stories_and_short_results(db_session):
    db_session.add_all([story(i, f"标题{i}") for i in range(1, 122)])
    db_session.add_all([story(122, "标题121！"), story(123, "过期", hours=26)])
    db_session.flush()
    items = dashboard_briefing(db_session, NOW, limit=100)["items"]
    assert len(items) == len({item["id"] for item in items}) == 100
    assert items[0]["id"] == 122
    assert {121, 123}.isdisjoint(item["id"] for item in items)
    assert len(dashboard_briefing(db_session, NOW, limit=1)["items"]) == 1
    assert dashboard_briefing(db_session, NOW + timedelta(days=2), limit=100)["items"] == []


def test_rated_stories_are_not_limited_to_48_or_padded(db_session):
    db_session.add_all([story(i, f"要闻{i}", importance=4) for i in range(1, 68)])
    db_session.flush()
    items = dashboard_briefing(db_session, NOW, limit=100)["items"]
    assert len(items) == 67
    assert all(i["kind"] == "rated" for i in items)
