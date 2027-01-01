"""Tests for presentation-only dispatches and source checks."""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select

from app.api.v1.news import _article_to_dict, _page_items, fetch_article_content
from app.services.news import press_discovery
from app.services.news._model_loader import NewsArticle as A
from app.services.news.acceptance import classify
from app.services.news.normalizer import NewsNormalizer
from app.services.news.press_registry import snapshot
from app.services.news.reading_evidence import eligible
from app.services.news.source_reading import eligible_for_page_fetch
from app.services.news.sources.cls import ClsCrawler
from app.services.news.wire_line import single_dispatch

LINE = "财联社1月2日电，测试港口恢复通航。"
AT = datetime(2027, 1, 1, 18, tzinfo=UTC)


def make(db, **updates):
    data = {
        "id": 9876,
        "type": -1,
        "ctime": int(AT.timestamp()),
        "title": LINE,
        "content": "",
        "brief": "",
    }
    data.update(updates)
    raw = ClsCrawler()._item_to_article(data)
    a = NewsNormalizer(db).normalize(raw)
    db.commit()
    return a


@pytest.mark.parametrize("content", ["", LINE])
def test_full_dispatch_not_a_missing_article(db_session, content):
    a = make(db_session, content=content, title=LINE if not content else "")
    assert single_dispatch(a)
    assert classify(a) == "wire_line"
    assert not a.engagement["reading_check"].get("last_failure")
    if not content:
        assert a.body is None and a.full_content is None
    assert not db_session.scalar(select(A.id).where(eligible_for_page_fetch()))
    assert not db_session.scalar(select(A.id).where(eligible(A)))
    assert fetch_article_content(a.id, db_session)["cached"]
    for compact in [True, False]:
        item = _page_items(db_session, [a], compact)[0]
        assert item["content_quality"] == "wire_line"
        assert item["evidence_status"] == "flash" and item["evidence_reason"] is None
        assert not item["summary_zh"]
    a.title = LINE.replace("通航", "作业")
    assert not single_dispatch(a)


@pytest.mark.parametrize(
    "changes",
    [
        {"title": "财联社1月2日电，详情请点击查看。"},
        {"type": 20021},
        {"title": LINE[:-1] + "…"},
        {"title": LINE.replace("2日", "1日")},
        {"brief": LINE},
        {"content": LINE + "还有下文。"},
        {"title": "港口恢复通航。"},
        {"is_vip": True},
        {"content_more": "另附正文"},
        {"content": "<img src='abc'/>"},
    ],
)
def test_not_a_complete_single_dispatch(db_session, changes):
    a = make(db_session, **changes)
    assert not single_dispatch(a)
    assert classify(a) != "wire_line"


def test_legacy_does_not_rewrite_receipts(db_session, monkeypatch):
    a = make(db_session, content=LINE)
    old = {"extra": {"cls_type": -1}}
    a.engagement = old
    a.published_at = AT.replace(tzinfo=None)
    a.fetched_at = a.published_at
    db_session.commit()
    assert _article_to_dict(a)["evidence_status"] == "flash"

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return datetime(2027, 1, 2, 10, tzinfo=tz)

    monkeypatch.setattr("app.services.news.press_registry.datetime", Clock)
    summary = snapshot(db_session)["channels"]["财联社"][0]
    assert summary["single"] == 1 and not summary["accepted"] and not summary["short"]
    assert a.engagement == old
    a.url = "https://example.org"
    assert not single_dispatch(a)


def test_web_discovery_identity_and_no_text_storage():
    title = "一条测试报道标题"
    url = "https://finance.people.com.cn/n1/2027/0101/c1004-40861965.html"
    root = press_discovery.ROOTS["人民网"]
    body = "<p>" + "交通服务与运输政策。" * 16 + "</p>"

    def run(content):
        pages = {
            root: f'<title>人民网</title><a href="{url}">{title}</a><a href="{url}">一段来源导语不应冒充标题</a>',
            url: f'<title>{title}--人民网</title><h1>{title}</h1>2027年01月01日<div id="rm_txt_zw">{content}</div>',
        }
        return press_discovery.check("人民网", date(2027, 1, 2), lambda u: pages[u].encode())

    valid = run(body * 2)
    assert valid["state"] == "bounded" and "交通" not in str(valid)
    assert run(body + "<img/>")["state"] == "mixed"
    assert run(body * 2 + "<p>（下转第2版）</p>")["state"] == "continuation"
    assert run(body)["state"] == "thin"
