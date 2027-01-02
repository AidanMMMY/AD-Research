"""An opaque article ID must never supply a missing day for time-sensitive evidence."""

from datetime import date

import pytest

from app.services.news import press_queue as queue
from app.services.news.sources import institutional

NAME = "国家邮政局"
FRONT = queue.targets()[NAME][0]
TITLE = "某局发布年末快递人员保障会议工作记录"
SLUG = "28f088c12cc844d7bda81e0284cf45c8"
PATH = f"/gjyzj/c100015/c100016/202612/{SLUG}.shtml"
URL = FRONT.rstrip("/") + PATH
DAY = date(2027, 1, 2)
INDEX = f"""<title>中华人民共和国国家邮政局</title>
<li><a href="{PATH}" title="{TITLE}">{TITLE[:12]}...</a><span>12-31</span></li>"""
HTML = f"""<title>{TITLE}</title>
<meta name="SiteIDCode" content="bm71000001">
<meta name="SiteName" content="中华人民共和国国家邮政局">
<meta name="SiteDomain" content="https://www.spb.gov.cn">
<meta name="ColumnName" content="行业要闻">
<meta name="ArticleTitle" content="{TITLE}">
<meta name="ContentSource" content="浙江省邮政管理局">
<meta name="PubDate" content="2026-12-31 08:38:16">
<h2>{TITLE}</h2>
<div class="info">
<p>日期：2026-12-31</p><p class="laiyuan">来源：浙江省邮政管理局</p>
</div>
<div class="detail-news"><p>{"本次会议记录第一部分。" * 14}</p>
<p>{"本次会议记录第二部分。" * 14}</p></div>"""


def check(index=INDEX, html=HTML):
    return queue.check(NAME, DAY, {FRONT: index.encode(), URL: html.encode()}.__getitem__)


def test_html_caption_over_opaque_id():
    result = check()
    assert result["state"] == "text_candidate" and result["paragraphs"] == 2
    assert result["article_date"] == "2026-12-31"
    assert TITLE not in str(result) and "本次会议" not in str(result)
    assert not any(pattern.fullmatch(URL) for _, pattern in institutional.SITES.values())


@pytest.mark.parametrize(
    "old,new",
    [
        ("12-31", ""),
        ("12-31", "11-30"),
        ("12-31", "12-20"),
        ("12-31", "12-32"),
        ("<span>", "<span hidden>"),
        ("<li>", "<div>"),
        ("title=", "ignored="),
        ("c100016", "c100017"),
        ("某局发布", "其他发布"),
        ("...", "等"),
    ],
)
def test_no_guessed_date_or_title(old, new):
    assert check(index=INDEX.replace(old, new, 1))["state"] == "no_stories"


@pytest.mark.parametrize(
    "old,new,state",
    [
        ("2026-12-31 08", "2026-12-28 08", "date_conflict"),
        ("日期：2026-12-31", "日期：2026-12-28", "date_conflict"),
        ("bm71000001", "unrelated", "identity"),
        ("行业要闻", "外部消息", "identity"),
        ("来源：浙江省", "来源：山东省", "origin"),
        (f"<h2>{TITLE}", "<h2>无关", "title"),
        ("<h2>", "<h2 hidden>", "visibility"),
        ("<p>本次会议", "<p>下转第2版", "continuation"),
    ],
)
def test_no_candidate_without_consistent_page(old, new, state):
    assert check(html=HTML.replace(old, new, 1))["state"] == state


def test_only_reopen_previous_local_failures(monkeypatch):
    from datetime import UTC, datetime

    now = datetime(2027, 1, 2, tzinfo=UTC)
    monkeypatch.setattr(queue, "targets", lambda: {NAME: (FRONT, "reviewed")})

    def pending(state, parser):
        receipt = {"state": state, "parser": parser, "checked_at": now.isoformat()}
        return queue.pending({NAME: receipt}, now)

    assert check()["parser"] == 3
    assert pending("title", 2) == [NAME]
    assert not pending("title", 3)
    for state in ("access", "policy", "cooldown", "unsafe", "text_candidate"):
        assert not pending(state, 2)
