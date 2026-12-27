import json
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest
from sqlalchemy import select

from app.services.news import discovery, rss_backoff
from app.services.news._model_loader import NewsArticle
from app.services.news.normalizer import NewsNormalizer
from app.services.news.sources.global_rss_batch import GLOBAL_RSS_FEEDS
from app.services.news.world_feeds import FIELD_DESKS, FIELD_FEEDS, LINK_ONLY_SOURCES


class State(dict):
    def set(self, k, v, **kw):
        if kw.get("nx") and k in self:
            return False
        self[k] = v
        return True

    def exists(self, k):
        return k in self


def test_registry():
    assert len(FIELD_FEEDS) > 80
    assert FIELD_DESKS["opinion"] and len(FIELD_DESKS["opinion"]) == 4
    for i in (0, 2):
        values = [r[i] for r in [*FIELD_FEEDS, *GLOBAL_RSS_FEEDS]]
        assert len(values) == len(set(values))
    for slug, _, url, _, _, desk in FIELD_FEEDS:
        key = "global_" + slug
        assert key in FIELD_DESKS[desk] and key in LINK_ONLY_SOURCES and url.startswith("https://")


async def test_link_integrity_and_topic_collisions(db_session, monkeypatch):
    monkeypatch.setenv("NEWS_WORLD_RSS_SOURCES", ",".join(FIELD_DESKS["opinion"]))
    state = State()
    stamp = format_datetime(datetime.now(UTC) - timedelta(minutes=5))

    def serve(req):
        slug = req.url.path.split("/")[-1]
        links = [
            f"https://medium.com/@someone/article-123456?source={slug}",
            "https://medium.com.evil.example/test",
            f"https://medium.com/@someone/{slug}-234567",
        ]
        content = "".join(
            f"<item><title>Article about {slug}</title><link>{url}</link><dc:creator>Writer</dc:creator><pubDate>{stamp}</pubDate><description>not stored</description></item>"
            for url in links
        )
        return httpx.Response(
            200,
            text='<rss xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>'
            + content
            + "</channel></rss>",
        )

    normalizer = NewsNormalizer(db_session)

    def save(rows):
        return sum(normalizer.normalize(row) is not None for row in rows)

    async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
        for i in range(6):
            await discovery.scan(i, client=client, state=state, write=save, pause=0)
            assert (await discovery.scan(i, client=client, state=state, write=save, pause=0))[
                "attempted"
            ] == 0
    db_session.commit()
    items = db_session.scalars(select(NewsArticle)).all()
    assert len(items) == 5
    assert all(
        a.author == "Writer" and "?" not in a.url and not a.full_content and not a.body
        for a in items
    )


async def test_discovery_backoff(monkeypatch):
    state = State()
    monkeypatch.setenv("NEWS_WORLD_RSS_SOURCES", ",".join(FIELD_DESKS["opinion"]))
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(429, headers={"Retry-After": "7200"})
        )
    ) as client:
        assert (
            sum(
                [
                    (
                        await discovery.scan(
                            i, client=client, state=state, write=lambda _: 0, pause=0
                        )
                    )["attempted"]
                    for i in range(6)
                ]
            )
            == 1
        )
    assert rss_backoff.cooldown(httpx.Response(429, headers={"Retry-After": "7200"})) == 7200


async def _observe(monkeypatch, xml, *, inserted=0):
    row = next(feed for feed in FIELD_FEEDS if feed[0].startswith("medium_"))
    monkeypatch.setenv("NEWS_WORLD_RSS_SOURCES", "global_" + row[0])
    state = State()
    requests = []
    received = []

    def serve(request):
        requests.append(request.url)
        return httpx.Response(200, text=xml)

    def write(rows):
        received.extend(rows)
        return inserted

    async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
        result = await discovery.scan(0, client=client, state=state, write=write, feeds=[row])
    assert len(requests) == 1
    return result, json.loads(state[discovery.PREFIX + row[0]]), received


@pytest.mark.parametrize(
    ("xml", "reason", "error"),
    [
        ("<rss><channel/></rss>", "empty_feed", False),
        ('<feed xmlns="http://www.w3.org/2005/Atom"/>', "empty_feed", False),
        ("<html><body>upstream unavailable</body></html>", "unsupported_feed", True),
        ("<rss><channel>", "invalid_xml", True),
        ("", "invalid_xml", True),
        ("x" * 2_000_001, "oversized", True),
    ],
)
async def test_feed_health_not_inferred_from_count(monkeypatch, xml, reason, error):
    result, status, rows = await _observe(monkeypatch, xml)
    assert not rows and status["diagnostics"][reason] == 1
    assert result["errors"] == int(error)
    assert ("partial_reason" in result) == error
    assert status["result"] == (reason if error else "no_recent_match")


def _entry(path="medium.com/example", minutes=2, author="Person", title="Private heading"):
    date = format_datetime(datetime.now(UTC) - timedelta(minutes=minutes)) if minutes else ""
    return (
        f"<item><title>{title}</title><link>https://{path}</link><author>{author}</author>"
        f"<pubDate>{date}</pubDate><description>Private content</description></item>"
    )


async def test_rejection_counts_preserve_evidence_boundaries(monkeypatch):
    entries = [
        _entry(minutes=120),
        _entry(minutes=-10),
        _entry(minutes=None),
        _entry(title=""),
        _entry(author=""),
        _entry(path="medium.com.evil.example/story"),
        _entry(path="medium.com/" + "a" * 1000),
    ]
    result, status, rows = await _observe(
        monkeypatch, "<rss><channel>" + "".join(entries) + "</channel></rss>"
    )
    assert not rows and result["errors"] == 0 and status["result"] == "no_recent_match"
    assert status["diagnostics"] == {
        "sampled": 7,
        "older": 1,
        "future": 1,
        "undated": 1,
        "missing_fields": 1,
        "missing_author": 1,
        "origin_mismatch": 1,
        "too_long": 1,
    }
    assert not any(s in json.dumps(status) for s in ("Private", "medium.com", "Person"))


@pytest.mark.parametrize("inserted", [0, 2])
async def test_bounded_observation_does_not_claim_all_candidates_inserted(monkeypatch, inserted):
    entries = [_entry(path=f"medium.com/article{i // 2}?n={i}") for i in range(60)]
    result, status, rows = await _observe(
        monkeypatch, "<rss><channel>\x01" + "".join(entries) + "</channel></rss>", inserted=inserted
    )
    assert status["diagnostics"] == {
        "sampled": 50,
        "duplicate_url": 2,
        "not_checked": 45,
        "recovered_xml": 1,
    }
    assert len(rows) == status["found"] == 3
    assert status["written"] == result["written"] == inserted
    assert status["result"] == ("saved" if inserted else "no_insert")
    assert all(row.body is None and row.body_html is None for row in rows)


def test_corrupt_cache_does_not_hide_other_feeds(monkeypatch):
    monkeypatch.setenv("NEWS_WORLD_RSS_SOURCES", ",".join(FIELD_DESKS["opinion"]))
    valid = {"at": datetime.now(UTC).isoformat(), "result": "no_recent_match", "written": 0}

    class Records:
        def mget(self, keys):
            assert len(keys) == 4
            return [b"{", b"[]", b'{"result":"saved"}', json.dumps(valid)]

    monkeypatch.setattr(discovery, "get_redis_client", Records)
    assert [feed["last"] for feed in discovery.catalog()] == [None, None, None, valid]


def test_source_monitor_separates_poll_age_from_publication_window(db_session, monkeypatch):
    from scripts import audit_news_discovery as monitor

    now = datetime(2026, 12, 27, 6, 0, tzinfo=UTC)
    sources = []
    for i, age in enumerate([0, 12, 91, None]):
        last = (
            None
            if age is None
            else {
                "at": (now - timedelta(minutes=age)).isoformat(),
                "result": "no_recent_match",
                "diagnostics": {"sampled": 4, "older": 4, "private": 1},
            }
        )
        sources.append({"source": f"global_{i}", "desk": "culture", "last": last})
    monkeypatch.setattr(monitor, "catalog", lambda: sources)
    for i, age in enumerate([1, 26, 2, -1, 1]):
        db_session.add(
            NewsArticle(
                id=i + 1,
                title="Hidden",
                language="fr",
                source=f"global_{i}",
                source_id=str(i),
                url_hash=str(i),
                url="https://example.org",
                title_zh=" " if i else "译文",
                published_at=(now - timedelta(hours=age)).replace(tzinfo=None),
                fetched_at=now.replace(tzinfo=None),
            )
        )
    db_session.flush()
    sample = monitor.audit(db_session, now)
    assert sample["latest_poll_within_90m"] == {"no_recent_match": 2}
    assert sample["no_record"] == sample["outside_90m"] == 1
    assert sample["counts"] == {"sampled": 8, "older": 8}
    assert sample["published_24h"] == {
        "sources": 2,
        "articles": 2,
        "titles_cached": 1,
        "body": 0,
        "full_content": 0,
        "rated": 0,
        "language": {"fr": 2},
        "desk": {"culture": 2},
    }
    assert "Hidden" not in json.dumps(sample)
