from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.core import database
from app.models.etl import ETLLog
from app.services.news import press_jobs
from app.services.news._model_loader import NewsArticle as A
from app.services.news.ingest_batch import persist_batch
from app.services.news.press_registry import snapshot
from app.services.news.press_sampling import Hold, PublicReader, sample
from app.services.news.reading_evidence import eligible, reason
from app.services.news.sources.isd_releases import FEED, collect

NOW = datetime(2027, 1, 1, 10, tzinfo=UTC)
TEXT = "<br/>".join(f"第{i}項資料。" + "閱讀原始數據以判斷實際進度。" * 9 for i in range(6))
URL = "https://www.info.gov.hk/gia/general/202701/01/P2026123100123.htm"
ITEM = f"""<item><link>{URL}</link><guid>{URL}</guid><title>測試稿</title>
<pubDate>Fri, 01 Jan 2027 15:25:00 +0800</pubDate>
<description><![CDATA[{TEXT}]]></description></item>"""
PAGE = f"""<title>測試稿</title><span id="PRHeadlineSpan">測試稿</span>
<span id="pressrelease">{TEXT}<div class="mB15 f15">完</div>
<div class="mB15 f15">2027年1月1日（星期五）<br/>香港時間15時25分</div></span>"""


def feed(item=ITEM):
    return (
        "<rss><channel><title>香港特區政府新聞公報</title>" + item + "</channel></rss>"
    ).encode()


def test_matched_script_ingest_and_boundaries(db_session):
    rows, stats = collect(lambda ids: set(), NOW, {FEED: feed(), URL: PAGE.encode()}.__getitem__)
    assert stats["checked"] == 1
    assert len(persist_batch(db_session, rows)) == 1
    assert not persist_batch(db_session, rows)
    a = db_session.scalar(select(A).where(eligible(A)))
    assert a and reason(a) is None and a.title == "測試稿" and "閱讀" in a.full_content
    assert not a.full_content.endswith("完") and len(a.full_content.splitlines()) == 6
    a.body = a.full_content = a.full_content.replace("項", "次")
    assert reason(a) == "unverified"


@pytest.mark.parametrize(
    "original,change,expected",
    [
        ("15時25分", "15時24分", "page_time"),
        ("完", "下轉", "ending"),
        ("測試稿", "別的稿", "title"),
        ("第2項", "第3項", "mismatch"),
        ("第2項", "<table></table>第2項", "template"),
        ("2027年1月1日", "2026年1月1日", "page_time"),
    ],
)
def test_mismatched_or_unfinished(original, change, expected):
    rows, stats = collect(
        lambda ids: set(),
        NOW,
        {FEED: feed(), URL: PAGE.replace(original, change).encode()}.__getitem__,
    )
    assert not rows and stats[expected] == 1 and stats["held_ids"] == ["P2026123100123"]


@pytest.mark.parametrize(
    "item",
    [
        ITEM.replace("www.info.gov.hk", "www.info.gov.hk.example"),
        ITEM.replace("Jan 2027", "Jan 2026"),
        ITEM.replace("15:25", "18:01"),
        ITEM.replace(TEXT, "簡介。"),
        ITEM.replace("15:25:00 +0800", "15:25:00"),
        ITEM.replace("第2項", "下轉第2版"),
        ITEM.replace("第2項", "詳見附件"),
        ITEM.replace("/202701/01", "/202701/02"),
    ],
)
def test_bad_feed_never_opens_article(item):
    assert not collect(lambda ids: set(), NOW, {FEED: feed(item)}.__getitem__)[0]


def test_bound_reads_and_stop_on_refusal():
    bulletin = feed("".join(ITEM.replace("00123.htm", f"{n:05d}.htm") for n in range(7)))
    calls = []

    def read(url):
        calls.append(url)
        if url == FEED:
            return bulletin
        if len(calls) == 3:
            raise Hold("access")
        return PAGE.encode()

    rows, stats = collect(lambda ids: {ids[0]}, NOW, read, {"P2026123100001"})
    assert len(rows) == 1 and stats["access"] == 1 and len(calls) == 3
    assert calls[1].endswith("00002.htm")
    rows, stats = collect(
        lambda ids: set(), NOW, lambda url: bulletin if url == FEED else PAGE.encode()
    )
    assert len(rows) == 3


def test_policy_denial(monkeypatch):
    reader = PublicReader(FEED)
    monkeypatch.setattr(reader, "_get", lambda url, policy: b"User-agent: *\nDisallow: /gia/")
    with pytest.raises(Hold, match="policy"):
        reader(FEED)


def paper(text=TEXT, date_text="2027年1月1日", path="content_1.html"):
    front = f'<title>湖北日报</title>{date_text}<a href="../../../content/202701/01/{path}">关于一项测试</a>'
    body = "<p>" + text.replace("<br/>", "</p><p>") + "</p>"
    story = f'<title>关于一项测试 湖北日报</title><div id="ozoom"><founder-content>{body}</founder-content></div>'
    return sample(
        "湖北日报", date(2027, 1, 1), lambda u: (front if "node_" in u else story).encode()
    )


def test_sampling_counts_nested_content_once_and_isolates():
    result = paper()
    assert result["state"] == "bounded" and result["paragraphs"] == 6 and "閱讀" not in str(result)
    assert paper(TEXT + "下转第2版")["state"] == "continuation"
    assert paper(TEXT + "<img>")["state"] == "mixed"
    assert paper(date_text="2026年1月1日")["state"] == "issue"
    assert paper(path="https://example.org/")["state"] == "no_stories"
    assert paper("短文。")["state"] == "thin"


def test_admin_snapshot_uses_latest_receipt_without_changing_directory(db_session):
    check = paper()
    db_session.add(
        ETLLog(
            job_name=press_jobs.PRESS_JOB,
            end_time=datetime.now(UTC),
            status="success",
            extra_data={"press": {"湖北日报": check, "安徽日报": check}},
        )
    )
    db_session.flush()
    data = snapshot(db_session)
    papers = [e for e in data["entries"] if e.get("party")]
    assert len(papers) == 31 and all(
        e.get("review") != "directory_only" or e.get("check") for e in papers
    )
    assert len([e for e in papers if e.get("server")]) == 10
    assert len([e for e in papers if e.get("repeated")]) == 1


def test_backoff_and_daily_rotation(monkeypatch, db_session):
    factory = sessionmaker(bind=db_session.get_bind())
    monkeypatch.setattr(press_jobs, "SessionLocal", factory)
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(
        press_jobs, "sample", lambda name, day, **kw: {"state": "thin", "issue": day.isoformat()}
    )
    monkeypatch.setattr(press_jobs, "collect", lambda *a, **kw: ([], {"access": 1, "held_ids": []}))
    first, second = press_jobs.poll_papers(), press_jobs.poll_papers()
    assert len(first["press"]) == 2 and not set(first["press"]).intersection(second["press"])
    assert press_jobs.poll_isd()["problems"] == 1
    assert press_jobs.poll_isd()["skip_reason"] == "publisher_pause"


def test_front_robots_only_known_positive():
    from app.services.news.press_sampling import document

    doc = '<title>日报</title><meta name="robots" content="all">'
    assert document(doc.encode()).title.text == "日报"
    with pytest.raises(Hold, match="policy"):
        document(doc.replace("all", "noindex,nofollow").encode())


def test_no_probe_on_cooldown():
    from unittest.mock import Mock

    state = Mock()
    state.exists.return_value = 1
    reader = PublicReader(FEED, state)
    with pytest.raises(Hold, match="cooldown"):
        reader(FEED)
    state.exists.assert_called_once_with("news:discovery:v1:host:www.info.gov.hk")


def test_national_date_conflict_preserved():
    from scripts.test_cn_press_national import DOC

    index = (
        '<title>人民日报</title><a href="../../../content/202701/01/content_1.html">第一句话</a>'
    )
    check = sample(
        "人民日报", date(2027, 1, 1), lambda url: (index if "node_" in url else DOC).encode()
    )
    assert check["state"] == "date_conflict" and "digest" not in check


def test_implicit_paragraph_endings_and_byline():
    from app.services.news.press_sampling import _paragraphs, document

    def parsed(name, extra=""):
        raw = f"<title>核对</title><founder-content>{extra}<p>{'甲' * 140}<p>{'乙' * 140}。</founder-content>".encode()
        return _paragraphs(name, document(raw).select_one("founder-content"), raw)

    parts, body, byline = parsed("内蒙古日报", "本报评论员")
    assert byline == "本报评论员" and len(parts) == 2 and len(body) == 281
    assert len(parsed("江西日报")[1]) == 281
    with pytest.raises(Hold, match="unmatched_text"):
        parsed("内蒙古日报", "本报评论员遗漏内容")
    with pytest.raises(Hold, match="unmatched_text"):
        parsed("江西日报", "本报评论员")


def test_only_retry_a_content_issue(monkeypatch):
    monkeypatch.setattr(press_jobs, "get_redis_client", lambda: None)
    for state in ["access", "policy", "network", "thin"]:
        calls = []

        def probe(*args, offset=0, state=state, calls=calls, **kwargs):
            calls.append(offset)
            return {"state": "bounded" if offset else state, "links": 2}

        monkeypatch.setattr(press_jobs, "sample", probe)
        result = press_jobs._probe("内蒙古日报", date(2027, 1, 1))
        if state == "thin":
            assert (
                calls == [0, 1]
                and result["first"]["state"] == state
                and result["state"] == "bounded"
            )
        else:
            assert calls == [0] and result["state"] == state


def test_energy_release_and_dedup(db_session):
    from datetime import timedelta

    from app.services.news.sources import nea

    now = datetime.now(UTC)
    local = now.astimezone(nea.SH)
    day = local.date().isoformat()
    title = "能源市场公开数据核对"
    path = local.strftime("%Y%m%d") + "/" + ("a" * 32) + "/c.html"
    root = f'<title>国家能源局</title><a href="{path}">{title}</a>'.encode()
    story = f"""<title>{title}</title>
    <meta name="SiteDomain" content="www.nea.gov.cn"><meta name="ContentSource" content="国家能源局">
    <meta name="ArticleTitle" content="{title}"><meta name="PubDate" content="{local:%Y-%m-%d %H:%M:%S}">
    <meta name="publishdate" content="{day}">
    <div class="article-title">{title}<span class="author">来源：国家能源局</span><span class="times">发布时间：{day}</span></div>
    <div id="detail"><div class="article-content"><p>{"市场公开数据。" * 25}</p><p>{"重点数据核对。" * 20}</p></div></div>"""
    url = nea.ROOT + path

    def fetch(page, old=(), hold=()):
        return nea.collect(
            {nea.ROOT: root, url: page.encode()}.__getitem__, lambda _: old, now, hold
        )

    rows, stats = fetch(story)
    assert len(rows) == 1 and not stats["held"]
    assert len(persist_batch(db_session, rows)) == 1 and not persist_batch(db_session, rows)
    row = db_session.scalar(select(A).where(eligible(A)))
    assert row and reason(row) is None and row.full_content == rows[0].body
    assert row.engagement["reading_check"]["signals"]["selected_tier"] == "official_html"
    row.fetched_at = now.replace(tzinfo=None) - timedelta(milliseconds=1)
    db_session.flush()
    assert snapshot(db_session)["channels"]["国家能源局"][0]["days"] == 1
    assert fetch(story, old={"a" * 32})[1]["existing"] == 1
    assert fetch(story, hold={"a" * 32})[1]["deferred"] == 1
    for part, alt in [
        ("<p>", "<p hidden>"),
        ("<p>", "<p><img>"),
        ("来源：国家能源局", "来源：其他"),
        ("发布时间：" + day, "发布时间：2020-01-01"),
        ("重点数据核对", "下转第2版"),
        ("市场公开数据", "见附件"),
    ]:
        assert not fetch(story.replace(part, alt))[0]
