from collections import Counter
from contextlib import nullcontext
from datetime import UTC, date, datetime, timedelta
from threading import Barrier, Lock
from urllib.parse import urlsplit

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.core import database
from app.models.etl import ETLLog
from app.services.news import press_jobs
from app.services.news import press_queue as q
from app.services.news.press_discovery import ROOTS
from app.services.news.press_registry import directory, snapshot
from app.services.news.press_sampling import PAPERS, Hold

NAME = "证券日报"
FRONT = q.targets()[NAME][0]
DAY = date(2027, 1, 2)
TITLE = "主要企业公布年度生产情况"
LINK = "/2027-01/01/t20270101_12345.html"
INDEX = f'<title>{NAME}</title><a href="{LINK}">{TITLE}</a>'
STORY = f'<title>{TITLE}</title><h1>{TITLE}</h1>2027-01-01<article><p>{"核对第一段。"*25}</p><p>{"核对第二段。"*25}</p></article>'


def test_local_manifest():
    names = Counter(r["name"] for r in directory()["entries"])
    hosts = set()
    assert len(q.targets()) >= 350
    for name, (url, source) in q.targets().items():
        assert names[name] == 1 and name not in PAPERS and name not in ROOTS
        u = urlsplit(url)
        assert u.scheme == "https" and not u.query and not u.fragment
        assert q.HOST.fullmatch(u.netloc) and q.PATH.fullmatch(u.path)
        assert urlsplit(source).scheme in {"https", "http"}
        assert u.netloc not in hosts
        hosts.add(u.netloc)


def attempt(index=INDEX, story=STORY):
    return q.check(
        NAME, DAY, {FRONT: index.encode(), FRONT.rstrip("/") + LINK: story.encode()}.__getitem__
    )


def test_candidate_not_article():
    result = attempt()
    assert result["state"] == "text_candidate" and result["paragraphs"] == 2
    assert result["article_date"] == "2027-01-01" and "核对" not in str(result)
    assert attempt(INDEX.replace(NAME, "不明入口"))["state"] == "masthead"
    assert attempt(story=STORY.replace("2027-01-01", "2026-01-01"))["state"] == "date_conflict"
    assert attempt(story=STORY.replace(TITLE, "不明标题"))["state"] == "title"


@pytest.mark.parametrize(
    "link",
    [
        "//localhost/20270101/a.htm",
        "https://other.com/20270101/x.htm",
        "/20270201/a.html",
        "/20261301/b.html",
        "/20260101/c.html",
        "/20270101/c.jsp",
        "/20270101/a.html?x=1",
    ],
)
def test_no_unsafe_or_stale_story(link):
    assert attempt(INDEX.replace(LINK, link))["state"] == "no_stories"


@pytest.mark.parametrize(
    "text,state",
    [
        ("转第2版", "continuation"),
        ("下转第3版", "continuation"),
        ("<img>", "mixed"),
        ("<p hidden>隐藏</p>", "visibility"),
        ("多出的文字", "unmatched_text"),
    ],
)
def test_bad_samples(text, state):
    assert (
        attempt(
            story=STORY.replace(
                "</article>",
                f"<p>{text}</p></article>" if state == "continuation" else text + "</article>",
            )
        )["state"]
        == state
    )


def test_private_address_and_off_site(monkeypatch):
    monkeypatch.setattr(q.socket, "getaddrinfo", lambda *args: [(0, 0, 0, "", ("127.0.0.1", 443))])
    r = q.DirectoryReader(FRONT)
    with pytest.raises(Hold, match="unsafe"):
        r(FRONT)
    with pytest.raises(Hold, match="off_site"):
        r("https://elsewhere.com/")


def test_history_replay(db_session, monkeypatch):
    monkeypatch.setattr(q, "targets", lambda: {NAME: (FRONT, "source")})
    now = datetime.now(UTC)

    def submit(hours, state="text_candidate", digest="a", day="2027-01-01", url=FRONT):
        db_session.add(
            ETLLog(
                job_name=q.JOB,
                end_time=now - timedelta(hours=hours),
                status="success",
                extra_data={
                    "press": {
                        NAME: {"state": state, "digest": digest, "article_date": day, "front": url}
                    }
                },
            )
        )
        db_session.flush()
        return q.receipts(db_session, now)

    assert q.pending(submit(175, "policy"), now) == [NAME]
    assert not q.pending(submit(150, "access"), now)
    assert q.pending(submit(95), now) == [NAME]
    assert submit(60, day="2027-01-02")[NAME]["distinct_days"] == 1
    assert submit(35, digest="b", day="2027-01-02")[NAME]["distinct_days"] == 2
    assert not q.pending(submit(12, digest="b", day="2027-01-02"), now)
    assert submit(1, "access", url="https://old.example/")[NAME]["state"] == "text_candidate"
    e = next(r for r in snapshot(db_session)["entries"] if r["name"] == NAME)
    assert e["intake"]["distinct_days"] == 2 and not e.get("scheduled")


def test_parallel_bounded_and_durable(db_session, monkeypatch):
    factory = sessionmaker(bind=db_session.get_bind())
    monkeypatch.setattr(press_jobs, "SessionLocal", factory)
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(press_jobs, "redis_lock", lambda *a, **kw: nullcontext(True))
    monkeypatch.setattr(press_jobs, "get_redis_client", lambda: None)
    gate = Barrier(4, timeout=5)
    lock = Lock()
    seen = set()

    def read(self, url):
        with lock:
            assert url not in seen
            seen.add(url)
        gate.wait()
        if url == next(iter(q.targets().values()))[0]:
            raise ValueError("private data")
        raise Hold("policy")

    monkeypatch.setattr(q.DirectoryReader, "__call__", read)
    for _ in range(2):
        answer = press_jobs.poll_intake()
        assert (
            len(answer["press"]) == 8
            and answer["written"] == 0
            and "private data" not in str(answer)
        )
    records = list(db_session.scalars(select(ETLLog).where(ETLLog.job_name == q.JOB)))
    assert len(records) == 2 and all(x.records_count == 0 for x in records)
    assert len(q.receipts(db_session, datetime.now(UTC))) == 16
    assert len(seen) == 16
    monkeypatch.setattr(press_jobs, "redis_lock", lambda *a, **kw: nullcontext(False))
    assert press_jobs.poll_intake()["skip_reason"] == "busy"
    monkeypatch.setenv("NEWS_PRESS_INTAKE", "0")
    assert press_jobs.poll_intake()["skip_reason"] == "disabled"


def test_first_pass_covers_whole_queue_across_restarts():
    now = datetime.now(UTC)
    latest = {}
    for i in range((len(q.targets()) + q.BATCH - 1) // q.BATCH):
        batch = q.pending(latest, now)
        assert not set(batch).intersection(latest)
        for name in batch:
            latest[name] = {"checked_at": now.isoformat(), "state": "text_candidate"}
        now += timedelta(minutes=20)
    assert set(latest) == set(q.targets()) and not q.pending(latest, now)
    assert len(q.pending(latest, now + timedelta(hours=10))) == 8


def test_connection_pins_ip_and_respects_policy(monkeypatch):
    from io import BytesIO
    from unittest.mock import Mock

    from urllib3.response import HTTPResponse

    pool = Mock()
    pool.return_value.urlopen.side_effect = [
        HTTPResponse(body=BytesIO(b"User-agent: *\nAllow: /"), status=200, preload_content=False),
        HTTPResponse(
            body=b"", status=302, headers={"Location": "https://other.site/"}, preload_content=False
        ),
    ]
    lookup = Mock(return_value=[(0, 0, 0, "", ("1.2.3.4", 443))])
    monkeypatch.setattr(q.socket, "getaddrinfo", lookup)
    monkeypatch.setattr(q.urllib3, "HTTPSConnectionPool", pool)
    reader = q.DirectoryReader(FRONT)
    monkeypatch.setattr(q.time, "sleep", lambda _: None)
    with pytest.raises(Hold, match="redirect"):
        reader(FRONT)
    assert lookup.call_count == 1 and pool.call_count == 2
    assert pool.call_args.args == ("1.2.3.4", 443)
    assert pool.call_args.kwargs["server_hostname"] == urlsplit(FRONT).netloc
    assert pool.return_value.urlopen.call_args.kwargs["redirect"] is False
