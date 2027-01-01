"""Admission is about a specific version of source text, before sorting / limiting."""

from collections import Counter
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from types import SimpleNamespace

import httpx
from sqlalchemy import select

from app.api.v1.news import _article_to_dict, _page_items, event_signals
from app.services.news import source_backlog
from app.services.news._model_loader import NewsArticle as A
from app.services.news.acceptance import stamp
from app.services.news.reading_evidence import eligible, rated, reason
from app.services.news.sources.global_rss_batch import DIFF, _Feed, _world_links
from app.services.news.sources.xinhua import XinhuaCrawler
from app.tests.news.evidence_sample import checked_story


def sample(i):
    return checked_story(
        A(
            id=i,
            title="National bulletin",
            url=f"https://example.org/{i}",
            url_hash=str(i),
            source_id=str(i),
            source="wire",
            importance=5,
            published_at=datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=1),
            event_category="policy",
            summary_zh="旧摘要",
        )
    )


def test_isolate_before_ranking_and_hide_old_results(db_session):
    rows = [sample(i) for i in range(1, 13)]
    (
        good,
        stale,
        revised,
        legacy,
        partial,
        clipped,
        ai,
        outbound,
        inbound,
        echo,
        title,
        malformed,
    ) = rows
    stale.engagement = {"reading_check": stale.engagement["reading_check"]}
    revised.full_content += "Correction"
    legacy.engagement = {}
    for row, signals in [(partial, {"http": 206}), (clipped, {"storage_clipped": True})]:
        row._reading_signals = signals
        stamp(row, "fetch")
    ai.source = "zhm_yna"
    outbound.full_content += "（下转第2版）"
    inbound.full_content = "（上接第1版）" + inbound.full_content
    echo.full_content = echo.title
    title.full_content = None
    malformed.engagement = {"reading_check": {"v": "unknown"}}
    for row in [outbound, inbound, echo, title]:
        stamp(row, "fetch")
    db_session.add_all(rows)
    db_session.flush()
    assert set(db_session.scalars(select(A.id).where(eligible(A)))) == {1, 2}
    assert list(db_session.scalars(select(A.id).where(rated(A)))) == [1]
    assert [r.id for r in rows if reason(r) is None] == [1, 2]
    for items in (_page_items(db_session, rows, True), [_article_to_dict(a) for a in rows]):
        assert items[0]["importance"] == 5
        assert items[1]["evidence_reason"] == "stale_analysis"
        assert all(a["importance"] is None and not a["summary_zh"] for a in items[1:])
        assert all(a["evidence_status"] == "lead_only" for a in items[2:])
        assert items[7]["evidence_reason"] == items[8]["evidence_reason"] == "truncated"
    out = event_signals(7, None, None, None, 3, 1, db_session)
    assert [x["id"] for x in out["items"]] == [good.id]
    assert revised.importance == 5 and revised.summary_zh == "旧摘要"


def test_article_ticket_does_not_sum_overlapping_samples():
    row = sample(1)
    row.full_content += "下转第2版"
    first = source_backlog.snapshot([row, row], {}, "a")
    second = source_backlog.snapshot([row], first, "b")
    (ticket,) = second["backlog"]
    assert ticket["count"] == 1 and ticket["first_seen"] == "a" and ticket["last_seen"] == "b"
    assert source_backlog.snapshot([sample(1)], second, "c")["backlog"] == []


async def test_never_date_xinhua_on_download():
    now = datetime.now(UTC)
    items = "".join(
        f"<item><title>要闻</title><link>https://news.cn/{i}</link><pubDate>{date}</pubDate>"
        "<description>导语</description></item>"
        for i, date in enumerate(
            ["", "bad", format_datetime(now + timedelta(days=1)), format_datetime(now)]
        )
    )
    result = await XinhuaCrawler().parse(
        SimpleNamespace(text=f"<rss><channel>{items}</channel></rss>")
    )
    assert [a.url for a in result] == ["https://news.cn/3"]
    assert result[0].engagement["feed_text_kind"] == "feed_summary"


async def test_diff_only_full_encoded_credited_fresh_articles():
    now = datetime.now(UTC)
    body = (
        "Open knowledge and research. Detailed community discussions and practical changes. " * 10
    )
    items = ""
    for i in range(6):
        host = "example.org" if i == 1 else "diff.wikimedia.org"
        date = now - timedelta(days=int(i == 2) * 3)
        text = body + "..." if i == 3 else body
        encoded = f"<content:encoded><![CDATA[<p>{text}</p>]]></content:encoded>" if i != 4 else ""
        author = "Editor" if i != 5 else ""
        items += f"<item><link>https://{host}/{i}</link><title>Study {i}</title><dc:creator>{author}</dc:creator><pubDate>{format_datetime(date)}</pubDate><description>Read our story</description>{encoded}</item>"
    data = f'<rss xmlns:content="http://purl.org/rss/1.0/modules/content/" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>{items}</channel></rss>'
    transport = httpx.MockTransport(lambda req: httpx.Response(200, text=data))
    counts = Counter()
    async with httpx.AsyncClient(transport=transport) as client:
        result = await _world_links(client, _Feed(*DIFF), 3, diagnostics=counts)
    assert [a.url for a in result] == ["https://diff.wikimedia.org/0"], counts
    assert result[0].author == "Editor" and result[0].body.strip() == body.strip()


def test_registry_does_not_turn_directory_entries_into_live_feeds(db_session):
    import pytest
    from fastapi import HTTPException

    from app.api.v1.news import press_inventory

    with pytest.raises(HTTPException) as denied:
        press_inventory(db_session, SimpleNamespace(role="reader"))
    assert denied.value.status_code == 403
    one, two = sample(1), sample(2)
    one.source = two.source = "chinanews_finance"
    two.full_content += "下转第2版"
    db_session.add_all([one, two])
    db_session.flush()
    info = press_inventory(db_session, SimpleNamespace(role="admin"))
    entries = info["entries"]
    assert sum(bool(r.get("party")) for r in entries) == 31
    assert len({r["province"] for r in entries if r.get("party")}) == 31
    assert [r["name"] for r in entries if r.get("party") and not r.get("page")] == ["青海日报"]
    assert len([r for r in entries if r["name"] == "贺州新闻网"]) == 1
    assert info["channels"]["中国新闻网"][0] == {
        "source": "chinanews_finance",
        "days": 1,
        "seen": 2,
        "accepted": 1,
        "short": 0,
        "missing": 0,
    }
    assert not info["channels"].get("杭州日报")


def test_people_dates_and_channel_failures(db_session):
    from app.models.etl import ETLLog
    from app.services.news.sources.ai_poll import _current_people_items

    now = datetime(2027, 1, 1, 18, tzinfo=UTC)
    good = SimpleNamespace(url="https://it.people.com.cn/n1/2027/0102/c1.html", published_at=now)
    bad = SimpleNamespace(url="http://it.people.com.cn/n/2014/1210/c1.html", published_at=now)
    old = SimpleNamespace(url="https://it.people.com.cn/old", published_at=now - timedelta(days=30))
    counts = Counter()
    assert _current_people_items([bad, good, old], now, counts) == [good]
    assert counts == {"date_conflict": 1, "outside_week": 1}
    db_session.add(
        ETLLog(
            job_name="news_aicn_a_60m",
            end_time=now,
            status="success",
            extra_data={
                "feed_outcomes": {
                    "cn_people_it": {"status": "candidates", "diagnostics": dict(counts)},
                    "other": {"status": "timeout"},
                }
            },
        )
    )
    db_session.flush()
    result = {"at": now.isoformat()}
    source_backlog.feed_failures(db_session, {}, result)
    assert {r["reason"] for r in result["feed_backlog"]} == {"unverified_time", "origin_network"}
    assert all(r["sample_id"] is None for r in result["feed_backlog"])


def test_dated_rankings_block_old_analysis_even_with_a_matching_digest(db_session):
    from app.services.news.reading_evidence import fingerprint

    bad, good, other = (sample(i) for i in (301, 302, 303))
    bad.source = good.source = "jiemian"
    other.source = "another_publisher"
    for row in (bad, other):
        row.full_content += "\n\n热门排行January 01\n\n- 一条推荐\n- 另一条推荐"
        token = fingerprint(row.full_content)
        row.engagement["reading_check"]["sha256"] = token
        row.engagement["rating_input_sha256"] = row.engagement["summary_input_sha256"] = token
    good.full_content += "\n热门排行发生变化，以下为原文的数据。"
    stamp(good, "fetch")
    db_session.add_all([bad, good, other])
    db_session.flush()
    assert reason(bad) == "ranking_tail"
    assert reason(other) is None and reason(good) is None
    assert set(db_session.scalars(select(A.id).where(eligible(A)))) == {302, 303}
    data = _article_to_dict(bad)
    assert data["full_content"] is None and data["summary_zh"] is None
    assert data["evidence_status"] == "lead_only" and data["importance"] is None
