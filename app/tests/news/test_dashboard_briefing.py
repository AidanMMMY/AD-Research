from datetime import UTC, datetime, timedelta

from app.services.news._model_loader import NewsArticle, NewsArticleSymbol
from app.services.news.briefing import dashboard_briefing
from app.tests.news.evidence_sample import checked_story

NOW = datetime(2026, 12, 25, 3, tzinfo=UTC)


def story(idx, title, hours=0, **kwargs):
    return checked_story(NewsArticle(
        id=idx,
        title=title,
        source=kwargs.pop("source", "press"),
        source_id=str(idx),
        url=f"https://example.org/{idx}",
        url_hash=str(idx),
        published_at=NOW.replace(tzinfo=None) - timedelta(hours=hours),
        **kwargs,
    ))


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


def test_cached_reading_desk_filters_and_links(db_session):
    from app.services.news.reading import reading_desk
    from app.services.news.world_feeds import LINK_ONLY_SOURCES

    digest = "货运量下降，仍需核对基数。"
    db_session.add_all([
        story(1, "Freight", 24, summary_zh=digest),
        story(2, "Freight", 25, summary_zh=digest),
        story(3, "提前", -1, summary_zh=digest),
        story(4, "标题", summary_zh="标题。"),
        story(5, "未生成"),
        story(6, "新闻", duplicate_of=1, summary_zh=digest),
        story(7, "索引", source=next(iter(LINK_ONLY_SOURCES)), summary_zh=digest),
        story(8, "标题二", summary_zh="EUR/USD -1%"),
        story(9, "Cost", title_zh="成本", summary_zh="成本增长。"),
        story(10, "COST ", title_zh="成本", summary_zh="成本增长。"),
    ])
    db_session.flush()
    result = reading_desk(db_session, NOW)
    assert [a["id"] for a in result["items"]] == [10, 1]
    assert result["items"][1]["published_at"] == result["start"]
    assert result["items"][0]["summary_zh"] == "成本增长。"
    assert "full_content" not in result["items"][0]
    assert result["limited"] is False


def test_newsroom_tracks_real_calls_only_and_expires(db_session, monkeypatch):
    from app.services.news import newsroom

    db_session.add_all(
        [
            story(201, "Original", title_zh="已翻译", body="not for the feed"),
            story(202, "duplicate", duplicate_of=201),
        ]
    )
    db_session.flush()
    desk = newsroom.Newsroom()
    clock = [1000]
    monkeypatch.setattr(newsroom, "time", lambda: clock[0])
    desk.committed("received", [201, 202, 203, 201])
    with desk.working("translating", [201]):
        events = desk.snapshot(db_session)["items"]
        assert [e["kind"] for e in events] == ["translating", "received"]
        assert events[0]["title"] == "已翻译"
        assert set(events[0]) == {"title", "kind", "source", "at", "id"}
        clock[0] += newsroom.LEASE
        assert [x["kind"] for x in desk.snapshot(db_session)["items"]] == ["received"]
    clock[0] += newsroom.WINDOW
    assert not desk.snapshot(db_session)["items"]


def test_newsroom_clears_on_failure_and_never_announces_failed_commit(db_session, monkeypatch):
    from app.services.news import content_fetcher, newsroom, scheduler_fetch_full_content

    article = story(204, "sample")
    db_session.add(article)
    db_session.flush()
    desk = newsroom.Newsroom()
    monkeypatch.setattr(newsroom, "desk", desk)
    results = iter([None, False, True])

    def fetch(self, key, force):
        assert desk.snapshot(db_session)["items"][0]["kind"] == "fetching"
        saved = next(results)
        if saved is None:
            raise OSError()
        return content_fetcher.FetchResult(True, "extracted", False, persisted=saved)

    monkeypatch.setattr(content_fetcher.ContentFetcher, "fetch", fetch)
    for expected in [[], [], ["stored"]]:
        scheduler_fetch_full_content._fetch_batch(db_session, [article])
        assert [x["kind"] for x in desk.snapshot(db_session)["items"]] == expected
