from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
from sqlalchemy import select

from app.services.news import discovery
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
    assert discovery.cooldown(httpx.Response(429, headers={"Retry-After": "7200"})) == 7200
