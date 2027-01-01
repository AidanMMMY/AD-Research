from datetime import UTC, datetime, timedelta

from sqlalchemy import event

from app.services.news._model_loader import NewsArticle
from app.services.news.market_events import market_events
from app.tests.news.evidence_sample import checked_story

NOW = datetime(2026, 12, 26, 15, tzinfo=UTC)


def story(idx, hours=1, **extra):
    return checked_story(NewsArticle(
        id=idx,
        source_id=str(idx),
        source="wire",
        url=f"https://example.org/{idx}",
        url_hash=str(idx),
        title=extra.pop("title", f"title {idx}"),
        importance=extra.pop("importance", 4),
        event_category=extra.pop("category", "geopolitics"),
        published_at=NOW.replace(tzinfo=None) - timedelta(hours=hours),
        **extra,
    ))


def test_market_window_is_utc_bounded_and_deduplicated(db_session):
    db_session.add_all(
        [
            story(1, 168, category="central_bank", title_zh="央行消息"),
            story(2, 0, category="election", body="x" * 700),
            story(3, 169),
            story(4, -1),
            story(5, importance=3),
            story(6, category="macro"),
            story(7, duplicate_of=2),
            story(8, title="  "),
            story(9, importance=None),
        ]
    )
    db_session.flush()
    data = market_events(db_session, NOW)
    assert data["as_of"] == NOW.isoformat()
    assert [x["id"] for x in data["items"]] == [2, 1]
    assert data["items"][1]["title_zh"] == "央行消息"
    assert data["items"][1]["published_at"] == data["from_date"]
    assert data["items"][0]["body"] == "x" * 240
    assert market_events(db_session, NOW + timedelta(days=10))["items"] == []


def test_latest_four_in_one_query_without_full_count(db_session):
    db_session.add_all(
        [story(i, category="trade_war" if i % 2 else "sanction") for i in range(1, 8)]
    )
    db_session.flush()
    statements = []

    def capture(_conn, _cursor, stmt, *_args):
        statements.append(stmt.lower())

    conn = db_session.connection()
    event.listen(conn, "before_cursor_execute", capture)
    try:
        data = market_events(db_session, NOW)
    finally:
        event.remove(conn, "before_cursor_execute", capture)
    assert [x["id"] for x in data["items"]] == [7, 6, 5, 4]
    assert len(statements) == 1 and "count(" not in statements[0]
    assert "full_content" not in statements[0].split(" from ")[0].split("\nfrom ")[0] and "limit" in statements[0]
