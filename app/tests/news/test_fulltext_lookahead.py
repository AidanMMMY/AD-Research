"""Exercise the scheduled drain without fetching URLs or calling any model."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.services.news import origin_pause
from app.services.news import scheduler_fetch_full_content as drain
from app.services.news._model_loader import NewsArticle


def _populate(db, hosts):
    now = datetime.now(UTC)
    rows = [
        NewsArticle(
            source="fixture",
            source_id=str(i),
            url_hash=f"lookahead-{i}",
            url=f"https://{host}/articles/{i}",
            title=f"Sample {i}",
            language="en",
            published_at=now - timedelta(minutes=i + 1),
        )
        for i, host in enumerate(hosts)
    ]
    db.add_all(rows)
    db.flush()
    return rows


@pytest.fixture
def simulate(db_session, monkeypatch):
    monkeypatch.setenv("NEWS_PACED_FULLTEXT", "1")
    monkeypatch.setenv("NEWS_FULLTEXT_LOOKAHEAD", "1")
    monkeypatch.setattr(origin_pause, "paused", lambda hosts: set(hosts) & {"blocked.test"})
    monkeypatch.setattr(drain, "BATCH_SIZE", 2)
    with (
        patch.object(drain, "SessionLocal", return_value=db_session),
        patch.object(db_session, "close"),
        patch("app.services.news.content_fetcher.ContentFetcher") as cls,
        patch("app.services.news.newsroom.desk") as desk,
    ):
        fetcher = cls.return_value
        fetcher.origin_outcome = "origin_html"
        fetcher.local_result = "local_candidate"
        fetcher.body_probe = None
        fetcher.fetch.return_value = SimpleNamespace(
            success=True, persisted=True, ai_cleanup_status="cleaned"
        )
        yield fetcher, desk


def test_paused_window_does_not_starve_other_sites(db_session, simulate, monkeypatch):
    rows = _populate(
        db_session, ["blocked.test"] * 20 + ["first.test", "second.test", "third.test"]
    )
    fetcher, desk = simulate
    monkeypatch.setenv("NEWS_FULLTEXT_LOOKAHEAD", "0")
    assert drain.run_fetch_full_content()["processed"] == 0
    fetcher.fetch.assert_not_called()
    monkeypatch.setenv("NEWS_FULLTEXT_LOOKAHEAD", "1")
    stats = drain.run_fetch_full_content()
    assert [c.args[0] for c in fetcher.fetch.call_args_list] == [rows[20].id, rows[21].id]
    assert stats["deferred_pause"] == 20
    assert stats["selected_beyond_first"] == stats["stored_beyond_first"] == 2
    assert stats["stored"] == stats["candidates_selected"] == stats["processed"] == 2
    assert stats["article_sources"]["fixture"]["stored_beyond_first"] == 2
    assert desk.committed.call_count == 2


def test_single_host_budget_shared_across_windows(db_session, simulate, monkeypatch):
    monkeypatch.setattr(drain, "BATCH_SIZE", 5)
    rows = _populate(
        db_session, ["one.test"] * 4 + ["blocked.test"] * 46 + ["one.test", "two.test"]
    )
    stats = drain.run_fetch_full_content()
    assert stats["stored"] == 5 and stats["stored_beyond_first"] == 1
    assert simulate[0].fetch.call_args.args[0] == rows[-1].id


def test_lookahead_stops_early_or_at_four_windows(db_session, simulate):
    rows = _populate(db_session, ["blocked.test"] * 80 + ["beyond.test"])
    stats = drain.run_fetch_full_content()
    assert stats["candidates_seen"] == 80 and not stats["processed"]
    rows[0].url = "https://other.test/a"
    rows[1].url = "https://other.test/b"
    db_session.flush()
    stats = drain.run_fetch_full_content()
    assert stats["candidates_seen"] == 20 and stats["stored"] == 2
    assert not stats["selected_beyond_first"]


def test_scheduled_receipt_does_not_claim_uncommitted_or_held(db_session, simulate):
    rows = _populate(db_session, ["blocked.test"] * 20 + ["other.test"] * 5)
    rows[20].engagement = {"reading_hold": "vip_preview"}
    rows[21].engagement = {"feed_only_reason": "program_notes"}
    rows[22].duplicate_of = rows[1].id
    rows[23].fulltext_attempts = 1
    rows[23].ai_cleaned_at = datetime.now(UTC)
    db_session.flush()
    simulate[0].fetch.return_value.persisted = False
    receipt = drain.run_scheduled_fetch.__wrapped__()
    stats = receipt["per_source"]["scheduled"]
    assert stats["selected_beyond_first"] == 1 and stats["deferred_retry"] == 1
    assert stats["stored_beyond_first"] == receipt["written"] == 0
    simulate[0].fetch.assert_called_once_with(rows[24].id, force=True)
    simulate[1].committed.assert_not_called()
