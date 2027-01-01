"""Offline fixtures only."""

import pytest

from scripts.cn_press_national import check

URL = "https://paper.people.com.cn/rmrb/pc/content/202701/01/content_1.html"
DOC = (
    '<title>样文</title><meta name="publishdate" content="2013-07-17">'
    '<div id="articleContent" style="display:none"><p>隐藏备份。</p></div>'
    '<div class="article"><p class="sec"><span class="date">《人民日报》（2027年01月01日 第 01 版）</span></p>'
    '<div id="ozoom"><!--enpcontent--><p>新华社北京1月1日电</p><p>'
    + "第一句话。" * 60
    + "</p><p>末段。</p><!--/enpcontent--></div></div>"
)


def test_wire():
    row = check(URL, DOC.encode())
    assert row["status"] == "text_candidate"
    assert row["issue_date"] == "2027-01-01" and row["meta_conflict"]
    assert row["xinhua_wire"] and row["paragraphs"] == 3
    assert "末段" not in str(row) and not row["analysis_allowed"]


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("2027年", "2026年", "edition_conflict"),
        ("人民日报", "中国城市报", "edition_conflict"),
        ("<!--/enpcontent-->", "", "boundary_missing"),
        ("末段。", "下转第二版。", "partial"),
        ("末段。", "付费阅读。", "partial"),
        ("末段。", "末段", "open_end"),
        ("末段。", "<img>末段。", "visual_review"),
        ("末段。", "<span hidden>末段。</span>", "visibility"),
        ("第一句话。", "", "thin"),
    ],
)
def test_hold(old, new, reason):
    row = check(URL, DOC.replace(old, new).encode())
    assert row["status"] == "hold" and row["reason"] == reason


def test_cross_host():
    assert check(URL.replace("paper.", "fake."), DOC.encode())["reason"] == "unrecognized_edition"


def test_gmrb():
    html = (
        DOC.replace("人民日报", "光明日报")
        .replace('class="date"', 'class="mob-version"')
        .replace('id="ozoom"', 'class="m-article-main"')
        .replace("末段。", "末段。</p><p>（作者：测试）")
    )
    url = URL.replace("paper.people.com.cn/rmrb/pc", "epaper.gmw.cn/gmrb/html")
    assert check(url, html.encode())["status"] == "text_candidate"
    assert check(url, html.replace("末段。", "末段").encode())["reason"] == "open_end"
