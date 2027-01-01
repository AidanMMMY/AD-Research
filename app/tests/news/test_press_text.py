from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select

from app.services.news import press_queue as q
from app.services.news._model_loader import NewsArticle as A
from app.services.news.ingest_batch import persist_batch
from app.services.news.press_sampling import Hold
from app.services.news.reading_evidence import eligible, reason
from app.services.news.sources import institutional as feed

NOW = datetime(2027, 1, 2, 0, tzinfo=UTC)
DAY = date(2026, 12, 30)
TITLE = "院所公布年度科研合作进展"
TEXT = (
    "<p>"
    + "学术会议讨论了研究工作的最新进展。" * 10
    + "</p><p>"
    + "下一步将联合开展测试并公开结果。" * 10
    + "</p>"
)
CAS = "https://www.cas.cn/yx/202612/t20261230_12345.shtml"
PAGE = f"""<title>{TITLE}</title><meta name="PubDate" content="2026-12-31 10:41">
<meta name="ContentSource" content="软件研究所,中国科学院">
<h2 class="xl_title">{TITLE}</h2><div class="fl_all"><span>2026年12月31日</span>软件研究所</div>
<div class="ykjj_txt">不是正文</div><div class="xl_content">{TEXT}</div>"""
GOV = "https://www.zyshgzb.gov.cn/n1/2026/1230/c459393-12345.html"
GOV_PAGE = f"""<title>{TITLE}</title><meta name="publishdate" content="2026-12-30">
<meta name="contentid" content="12345"><meta name="catalogs" content="459393">
<meta name="source" content="来源：中央社会工作部"><span class="origin">| 来源：中央社会工作部</span>
<h1 class="title">{TITLE}</h1><span class="date">2026年12月30日 06:10</span>
<div class="content-article"><div class="article-context">{TEXT}
<center><table align="center" border="0" width="40%"><tr></tr></table></center>
<p class="editor g-text-right">(责编：王小明 签发：周小明)</p></div></div>"""


def parse(html=PAGE, url=CAS, now=NOW):
    return feed.parse(
        "cn_cas_yx" if "cas.cn" in url else "cn_zyshgzb", url, DAY, {TITLE}, html.encode(), now
    )


@pytest.mark.parametrize("html,url", [(PAGE, CAS), (GOV_PAGE, GOV)])
def test_verified_ingest(db_session, html, url):
    row = parse(html, url)
    assert feed.verified(row)
    assert row.extra["path_date"] == DAY.isoformat()
    assert row.body == TEXT.replace("</p><p>", "\n").removeprefix("<p>").removesuffix("</p>")
    if url == CAS:
        assert row.published_at == datetime(2026, 12, 31, 2, 41, tzinfo=UTC)
    assert len(persist_batch(db_session, [row])) == 1
    assert not persist_batch(db_session, [row])
    item = db_session.scalar(select(A).where(eligible(A)))
    assert item and reason(item) is None and item.full_content == row.body
    row.body += "篡改"
    assert not feed.verified(row)


@pytest.mark.parametrize(
    "old,new",
    [
        ("软件研究所,", "未经核实,"),
        ("2026年12月31日", "2026年12月30日"),
        ("2026-12-31", "2026-12-28"),
        ('class="xl_content"', 'class="xl_content" hidden'),
        ("<p>", "<p><img>"),
        ("<p>", "<p>下转第2版"),
        ("<p>", "<p>解锁全文"),
        ("<p>", "<p>禁止转载"),
        ("<p>", "<p>详见附件"),
        ("<p>", "<p><a href='a.pdf'>下载</a>"),
        ("<p>", "<p><a rel='next'>第二篇</a>"),
        ("<p>", "<p><video></video>"),
        ("<p>", "不在段落内<p>"),
        (TITLE, "另一个标题"),
    ],
)
def test_hold(old, new):
    with pytest.raises(Hold):
        parse(PAGE.replace(old, new))


@pytest.mark.parametrize(
    "old,new",
    [
        ("<tr></tr>", "<tr><td>重要数据</td></tr>"),
        ("12345", "12346"),
        ("责编：", "附录："),
        ("| 来源：中央社会工作部", "| 来源：其他机构"),
    ],
)
def test_government_guards(old, new):
    with pytest.raises(Hold):
        parse(GOV_PAGE.replace(old, new), GOV)


def test_bounds():
    for now in (NOW - timedelta(days=3), NOW + timedelta(days=10)):
        with pytest.raises(Hold):
            parse(now=now)
    with pytest.raises(Hold):
        parse(url=CAS.replace("cas.cn", "cas.cn.invalid"))
    with pytest.raises(Hold):
        parse(url=CAS.replace("/yx/", "/cm/"))


def test_one_alternative():
    day = NOW.date()
    v = "https://www.workercn.cn/c/2026-12-30/1234.shtml"
    first = (DAY, v)
    second = (DAY, v.replace("1234", "8888"))
    choices = {first: {TITLE}, second: {TITLE}}
    page = f'<title>{TITLE}</title><h1 class="ctitle">{TITLE}</h1><meta name="publishdate" content="2026-12-30 09:00:00"><span class="time">2026-12-30 09:00</span><div class="left"><div class="ccontent">{TEXT}</div></div>'
    calls = []

    def read(url):
        calls.append(url)
        return (page.replace(TEXT, "<video></video>") if url == v else page).encode()

    result = {}
    q._sample(choices, first, read, result, day)
    assert (
        calls == [v, second[1]]
        and result["state"] == "text_candidate"
        and result["first"]["state"] == "video"
    )
    assert result["first"]["url"] == v and result["url"] == second[1] and TITLE not in str(result)
    calls.clear()

    def denied(url):
        calls.append(url)
        raise Hold("access")

    with pytest.raises(Hold):
        q._sample(choices, first, denied, {}, day)
    assert calls == [v]


def test_no_repeat_after_hold():
    front = q.targets()["中国科学院"][0]
    index = (
        "<title>中国科学院</title>"
        + "".join(f'<a href="{CAS.replace("12345",str(i))}">{TITLE}</a>' for i in range(10))
    ).encode()

    def read(url):
        if url == front:
            return index
        if url.endswith("_5.shtml"):
            raise Hold("policy")
        return PAGE.encode()

    rows, stats = feed.collect("cn_cas_yx", read, lambda ids: {"9"}, NOW, {"8"})
    assert len(rows) == 2 and stats["checked"] == 3 and stats["stop"] == "policy"
    assert stats["held"] == {"5": "policy"}


OFFICE = CAS.replace("/yx/", "/yw/")
OFFICE_PAGE = (
    PAGE.replace("软件研究所", "办公厅")
    + f"""
<meta name="SiteName" content="中国科学院">
<meta name="SiteDomain" content="www.cas.cn">
<meta name="ColumnName" content="院内要闻">
<meta name="ArticleTitle" content="{TITLE}">"""
)


@pytest.mark.parametrize("path,column", [("yw", "院内要闻"), ("sygz", "工作进展")])
def test_office_identity_and_storage(db_session, path, column):
    url = OFFICE.replace("/yw/", f"/{path}/")
    html = OFFICE_PAGE.replace("院内要闻", column).encode()
    row = feed.parse("cn_cas_office", url, DAY, {TITLE}, html, NOW)
    assert row.author == "中国科学院办公厅" and row.published_at.date() == DAY + timedelta(days=1)
    assert feed.verified(row) and len(persist_batch(db_session, [row])) == 1
    assert not persist_batch(db_session, [row])
    item = db_session.scalar(select(A).where(eligible(A)))
    assert item and reason(item) is None and item.full_content == row.body
    with pytest.raises(Hold, match="identity"):
        feed.parse("cn_cas_yx", url, DAY, {TITLE}, html, NOW)


@pytest.mark.parametrize(
    "old,new",
    [
        ("办公厅,中国科学院", "办公厅"),
        ("办公厅,中国科学院", "其他人,中国科学院"),
        ("办公厅</div>", "科研所</div>"),
        ("办公厅</div>", "<span hidden>办公厅</span></div>"),
        ("院内要闻", "工作进展"),
        ("www.cas.cn", "other.cas.cn"),
        (f'content="{TITLE}"', 'content="题文不符"'),
        ("<p>", "<p><img>"),
        ("<p>", "<p>附件"),
    ],
)
def test_office_rejects_unverified_pages(old, new):
    html = OFFICE_PAGE.replace(old, new).encode()
    with pytest.raises(Hold):
        feed.parse("cn_cas_office", OFFICE, DAY, {TITLE}, html, NOW)


def test_ministry_notice_only():
    html = GOV_PAGE.replace("459393", "459387")
    url = GOV.replace("459393", "459387")
    assert feed.verified(parse(html, url))
    with pytest.raises(Hold, match="identity"):
        parse(GOV_PAGE, url)
    with pytest.raises(Hold, match="origin"):
        parse(html.replace("中央社会工作部", "地方社会工作"), url)
    with pytest.raises(Hold, match="visibility"):
        parse(html.replace('class="origin"', 'class="origin" hidden'), url)


@pytest.mark.parametrize("region,source", [("福建", "福建社会工作"), ("重庆", "重庆社会工作瞭望")])
def test_local_news_is_only_a_sample(region, source):
    from app.services.news.press_sampling import document

    html = (
        GOV_PAGE.replace("459393", "459403")
        .replace("来源：中央社会工作部", "来源：" + source)
        .replace(TITLE, region + TITLE)
        .replace("</title>", "--中共中央社会工作部</title>")
    )
    url = GOV.replace("459393", "459403")
    titles = {region + "|" + TITLE}
    result = {"url": url}
    q._story(document(html.encode()), DAY, titles, result)
    assert result["state"] == "text_candidate"
    with pytest.raises(Hold, match="identity"):
        feed.parse("cn_zyshgzb", url, DAY, titles, html.encode(), NOW)
    with pytest.raises(Hold, match="title"):
        q._story(document(html.encode()), DAY, {region + "|" + TITLE[:-1]}, result)
    with pytest.raises(Hold, match="origin"):
        q._story(document(html.replace(source, "未知").encode()), DAY, titles, result)
    with pytest.raises(Hold, match="origin"):
        q._story(document(html.replace("12345", "12346").encode()), DAY, titles, result)


def test_pause_is_shared_by_publisher(db_session, monkeypatch):
    from contextlib import nullcontext

    from sqlalchemy.orm import sessionmaker

    from app.core import database
    from app.models.etl import ETLLog
    from app.services.news import press_jobs

    factory = sessionmaker(bind=db_session.get_bind())
    monkeypatch.setattr(press_jobs, "SessionLocal", factory)
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(press_jobs, "redis_lock", lambda *a, **kw: nullcontext(True))
    monkeypatch.setattr(press_jobs, "get_redis_client", lambda: None)
    monkeypatch.setattr(press_jobs, "_write_to_db", lambda *a, **kw: 0)
    calls = []

    def denied(self, url):
        calls.append(url)
        raise Hold("access")

    monkeypatch.setattr(q.DirectoryReader, "__call__", denied)
    assert press_jobs.poll_institution("cn_cas_office")["press"]["stop"] == "access"
    assert press_jobs.poll_institution("cn_cas_yx")["skip_reason"] == "publisher_pause"
    assert calls == [q.targets()["中国科学院"][0]]
    receipt = db_session.scalar(select(ETLLog).where(ETLLog.job_name == "news_cn_cas_office_6h"))
    assert receipt.status == "failed" and receipt.extra_data["press"]["stop"] == "access"
    monkeypatch.setenv("CN_CAS_OFFICE_ENABLED", "0")
    assert press_jobs.poll_institution("cn_cas_office")["skip_reason"] == "disabled"
