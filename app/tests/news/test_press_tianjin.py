"""Offline institutional intake. Synthetic pages only, no third-party content."""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select

from app.services.news import press_queue
from app.services.news._model_loader import NewsArticle as A
from app.services.news.ingest_batch import persist_batch
from app.services.news.observations import SOURCE_TO_JOB
from app.services.news.press_registry import MAPPING
from app.services.news.press_sampling import Hold
from app.services.news.reading_evidence import eligible, reason
from app.services.news.sources import institutional as feed

SOURCE = "cn_tj_gov"
DAY = date(2026, 12, 30)
NOW = datetime(2027, 1, 2, 0, tzinfo=UTC)
FRONT = "https://www.tj.gov.cn/"
URL = FRONT + "sy/zwdt/bmdt/202612/t20261230_12345.html"
TITLE = "部门工作进展汇总"
BODY = "全市会议记录部门工作安排。" * 10 + "\n" + "今后会继续公开工作进展。" * 10
HTML = f"""<title>{TITLE}_部门动态_天津政务网</title>
<meta name="SiteName" content="天津政务网"><meta name="SiteDomain" content="https://www.tj.gov.cn">
<meta name="SiteIDCode" content="1200000052"><meta name="ColumnId" content="47688">
<meta name="ColumnName" content="部门动态"><meta name="ArticleId" content="12345">
<meta name="ArticleTitle" content="部门工作<br>进展汇总">
<meta name="ArticleIsFile" content="0"><meta name="ArticleFileTime" content="">
<meta name="PubDate" content="2026-12-30 10:08:37"><meta name="PubTime" content="2026-12-30 16:30:24">
<meta name="ContentSource" content="市应急管理局">
<div class="qt-title_block"><div class="qt-title">部门工作<br>进展汇总</div></div>
<div class="xw-xtitle"><span class="p-title">来源：市应急管理局</span>
<span class="p-title">发布时间：2026-12-30 10:08</span></div>
<div id="zoom" class="xw-txt"><div class="TRS_UEDITOR">
<p>{BODY.splitlines()[0]}</p><p><strong>{BODY.splitlines()[1]}</strong></p></div></div>
<footer>站点声明</footer>"""


def parse(html=HTML, url=URL, now=NOW):
    return feed.parse(SOURCE, url, DAY, {TITLE}, html.encode(), now)


@pytest.mark.parametrize("district", [False, True])
def test_tianjin_author_and_publication_time(db_session, district):
    if district:
        html = (
            HTML.replace("市应急管理局", "东丽区政府")
            .replace("部门动态", "各区动态")
            .replace("47688", "47687")
        )
        row = parse(html, URL.replace("bmdt", "gqdt"))
        assert row.author == "东丽区政府"
    else:
        row = parse()
        assert row.author == "市应急管理局"
    assert row.published_at == datetime(2026, 12, 30, 2, 8, 37, tzinfo=UTC)
    assert row.extra["pub_time"] == "2026-12-30 16:30:24"
    assert row.extra["pub_date"] == "2026-12-30 10:08:37"
    assert feed.verified(row) and row.body == BODY
    assert len(persist_batch(db_session, [row])) == 1
    assert not persist_batch(db_session, [row])
    item = db_session.scalar(select(A).where(eligible(A)))
    assert item and reason(item) is None and item.full_content == BODY
    assert (
        item.author == row.author and item.engagement["extra"]["pub_time"] == row.extra["pub_time"]
    )
    row.author = "转载"
    assert not feed.verified(row)


@pytest.mark.parametrize(
    "old,new",
    [
        ("1200000052", "1200000053"),
        ("47688", "47687"),
        ("12345", "12346"),
        ("市应急管理局", "某日报"),
        ("市应急管理局", "东丽区政府"),
        ("来源：市应急管理局", "来源：市农业农村委"),
        ("发布时间：2026-12-30 10:08", "发布时间：2026-12-30 16:30"),
        ("2026-12-30 16:30:24", "2026-12-31 16:30:24"),
        ("2026-12-30", "2026-12-29"),
        ("部门工作<br>进展汇总", "部门工作<br/>进展汇总"),
        ('ArticleIsFile" content="0"', 'ArticleIsFile" content="1"'),
        ('ArticleFileTime" content=""', 'ArticleFileTime" content="2026-12-30"'),
        ('class="p-title"', 'class="p-title" hidden'),
        ('class="TRS_UEDITOR"', 'class="other"'),
        ('<div class="TRS_UEDITOR">', '<p>附加内容。</p><div class="TRS_UEDITOR">'),
        ("<strong>", '<a href="https://example.org">外部原文</a><strong>'),
        ("<p>", "<p>见附件"),
        ("站点声明", "谢绝转载"),
        ("站点声明", "下转第2版"),
    ],
)
def test_hold_wrong_author_reprints_attachments_and_conflicts(old, new):
    with pytest.raises(Hold):
        parse(HTML.replace(old, new))


def test_tianjin_future_and_wrong_path():
    with pytest.raises(Hold, match="date_conflict"):
        parse(now=datetime(2026, 12, 30, 7, tzinfo=UTC))
    with pytest.raises(Hold, match="date_conflict"):
        parse(now=NOW + timedelta(days=7))
    for url in [URL.replace("bmdt", "tpxw"), URL.replace("20261230", "20261231"), URL + "?x=2"]:
        with pytest.raises(Hold, match="identity"):
            parse(url=url)


def test_tianjin_budget_and_replay():
    assert press_queue.targets()["天津政务网"][0] == FRONT
    assert MAPPING["天津政务网"] == (SOURCE,)
    assert SOURCE_TO_JOB[SOURCE] == "news_cn_tj_gov_6h"
    pages = {URL.replace("12345", str(i)): HTML.replace("12345", str(i)).encode() for i in range(7)}
    pages[FRONT] = (
        "<title>天津政务网</title>"
        + "".join(f'<a href="{url}">{TITLE}</a>' for url in pages)
        + f'<a href="{URL.replace("bmdt", "tpxw")}">{TITLE}</a>'
    ).encode()
    known = {"6"}
    for count in (4, 1, 0):
        rows, stats = feed.collect(SOURCE, pages.__getitem__, lambda ids: known.copy(), NOW, {"5"})
        assert stats == {"candidates": 7, "checked": count, "held": {}}
        assert len(rows) == count
        known.update(r.source_id for r in rows)
    assert "5" not in known


@pytest.mark.parametrize(
    "other,title",
    [(URL.replace("bmdt", "gqdt"), TITLE), (URL, "同一链接另一个标题")],
)
def test_tianjin_one_article_one_path_and_headline(other, title):
    index = (
        f'<title>天津政务网</title><a href="{URL}">{TITLE}</a><a href="{other}">{title}</a>'
    ).encode()
    rows, stats = feed.collect(SOURCE, {FRONT: index}.__getitem__, lambda ids: set(), NOW, set())
    assert not rows and stats["checked"] == 0 and stats["held"] == {"12345": "identity"}


def test_tianjin_poll_status_and_retry(db_session, monkeypatch):
    from contextlib import nullcontext

    from sqlalchemy.orm import sessionmaker

    from app.core import database
    from app.models.etl import ETLLog
    from app.services.news import press_jobs

    class Clock:
        @staticmethod
        def now(tz):
            return NOW.astimezone(tz)

    sessions = sessionmaker(bind=db_session.get_bind())
    monkeypatch.setattr(press_jobs, "SessionLocal", sessions)
    monkeypatch.setattr(database, "SessionLocal", sessions)
    monkeypatch.setattr(press_jobs, "datetime", Clock)
    monkeypatch.setattr(press_jobs, "get_redis_client", lambda: None)
    monkeypatch.setattr(press_jobs, "redis_lock", lambda *a, **kw: nullcontext(True))
    monkeypatch.setenv("CN_TJ_GOV_ENABLED", "1")
    monkeypatch.setenv("NEWS_INSTITUTIONAL_RELEASES", "1")
    visited = []

    def read(self, url):
        visited.append(url)
        if url == FRONT:
            return f'<title>天津政务网</title><a href="{URL}">{TITLE}</a>'.encode()
        assert url == URL
        return HTML.encode()

    def isolated_write(rows, outcomes):
        with sessions() as db:
            return len(persist_batch(db, rows, outcomes))

    monkeypatch.setattr(press_queue.DirectoryReader, "__call__", read)
    monkeypatch.setattr(press_jobs, "_write_to_db", isolated_write)
    assert press_jobs.poll_institution(SOURCE)["written"] == 1
    receipt = db_session.scalar(select(ETLLog).where(ETLLog.job_name == SOURCE_TO_JOB[SOURCE]))
    assert receipt.extra_data["press"]["outcomes"] == {"written": 1}
    assert press_jobs.poll_institution(SOURCE)["written"] == 0
    monkeypatch.setenv("CN_TJ_GOV_ENABLED", "0")
    assert press_jobs.poll_institution(SOURCE)["skip_reason"] == "disabled"
    assert visited == [FRONT, URL, FRONT]
