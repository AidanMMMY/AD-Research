"""Strict prose reconstruction, with no network calls or stored publisher data."""

from datetime import datetime

import pytest

from app.services.news._model_loader import NewsArticle
from app.services.news.content_fetcher import _clean_jina_body
from app.services.news.publisher_sections import public_section

URL = "https://www.leiphone.com/category/industrynews/story1.html"
TITLE = "工业园试产说明"
PARTS = [
    f"这是第{n}批试产后的情况说明。" + "仅有初步产量，投产日期仍要等待后续披露。" * 4
    for n in [1, 2, 3, 4]
]
TEXT = "\n\n".join(PARTS)
HTML = f"""<html><head><link rel="cannoical" href="{URL}"></head><body>
<div class="article-template"><div class="article-title"><h1>{TITLE}</h1>
<table><tr><td class="time">2027-01-02 15:35</td></tr></table></div>
<a class="cmtNums"><p>0</p></a><div class="article-left">
<div class="lph-article-comView"><!-- 正文内容 -->
<p>{PARTS[0]}</p><p><img alt="{TITLE}"></p><p>{PARTS[1]}</p>
<p><span style="color:#AACCE0;">{PARTS[2]}</span></p><p><strong>{PARTS[3]}</strong></p>
<p style="display:none">雷峰网 雷峰网(公众号：雷峰网)</p><!-- 正文内容结束 -->
</div><div class="pageActive">相关资讯</div></div></div></body></html>"""


@pytest.fixture
def article():
    return NewsArticle(
        source="global_leiphone",
        title=TITLE,
        url=URL,
        published_at=datetime(2027, 1, 2, 7, 35),
        body="".join(PARTS),
    )


def test_comment_count_does_not_remove_verified_prose(article):
    assert _clean_jina_body("0\n\n" + TEXT, TITLE) == ""
    assert public_section(HTML, article, "", 10000) == TEXT
    assert _clean_jina_body(TEXT, TITLE) == TEXT


@pytest.mark.parametrize(
    "old,new",
    [
        ("15:35", "15:36"),
        (URL, URL + "?preview"),
        (TITLE, "同题他文"),
        ("正文内容 -->", "正文内容 -->漏掉的一段。"),
        ("0</p>", "评论</p>"),
        ("color:#AACCE0;", "visibility:hidden"),
        ("雷峰网(公众号：雷峰网)", "被隐藏的重要信息"),
        (PARTS[-1], PARTS[-1] + "尚未获批。"),
        ("相关资讯", "未经授权禁止转载"),
        ("<strong>", "<strong hidden>"),
        ("<strong>", "<script>"),
        ("</body>", '<a rel="next">next</a></body>'),
        ("<!-- 正文内容结束 -->", "<table><tr><td>12</td></tr></table>"),
    ],
)
def test_reject_unverified_prose(article, old, new):
    assert public_section(HTML.replace(old, new), article, "", 10000) is None


@pytest.mark.parametrize(
    "separator,expected",
    [
        ("<br>", "회사 동향 시장 소식"),
        ("<br/>\n", "회사 동향 시장 소식"),
        ("<br hidden>", None),
        ("<a>구독</a>", None),
        ("<span>더보기</span>", None),
    ],
)
def test_korean_subheading_allows_only_plain_line_breaks(separator, expected):
    title = "시장"
    url = "https://www.donga.com/news/Inter/article/all/20270102/1234/1"
    prose = [
        f"{i}차 보고서입니다. " + "시장 상황에 대한 예시입니다. " * 7 + "검토가 필요합니다."
        for i in range(3)
    ]
    row = NewsArticle(
        source="global_donga",
        title=title,
        url=url,
        body=prose[0],
        published_at=datetime(2027, 1, 2, 7, 35),
    )
    html = f"""<html><head><link rel="canonical" href="{url}"><meta property="article:published_time" content="2027-01-02T16:35:00+09:00"></head>
    <body><main id="contents"><h1>{title}</h1><div class="view_body"><div class="main_view">
    <section class="news_view"><h2 class="sub_tit">회사 동향{separator}시장 소식</h2>
    {"<br>".join(prose)}<br>(서울=뉴스1)</section>
    <div class="article_end"></div></div></div></main></body></html>"""
    result = public_section(html, row, "공유하기", 10000)
    assert result == ("\n\n".join([expected, *prose, "(서울=뉴스1)"]) if expected else None)
