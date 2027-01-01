"""Synthetic fixtures only. No network calls or publisher text."""

from datetime import date

import pytest

from app.services.news.print_continuation import MAX_BYTES, ROOT, join_issue
from scripts.cn_press_join import review

ISSUE = date(2027, 1, 1)
TITLE = "测试刊物"
BASE = ROOT + "2027/01/01/"
INDEX = "page_list_20270101.html"
FIRST = "article_detail_1_20270101A011.html"
SECOND = "article_detail_1_20270101A021.html"
LIST = "article_list_1_20270101A02.html"


def fixtures(count=2):
    files = {}
    catalog = ""
    for n in range(1, count + 1):
        code = f"1_20270101A{n:02d}.html"
        page = "page_detail_" + code
        listing = "article_list_" + code
        article = f"article_detail_1_20270101A{n:02d}1.html"
        label = f"第A{n:02d}版：测试"
        catalog += f'<li><a title="{label}" href="{page}">{label}</a></li>'
        files[page] = (
            f"<title>测试_{ISSUE}_杭州日报</title>"
            f'<iframe src="{INDEX}"></iframe><iframe src="{listing}"></iframe>'
        )
        files[listing] = (
            f'<div class="page-list-box"><div class="page-title">{label}</div></div>'
            f'<ul class="page-list"><li><a href="{article}">{TITLE}</a></li></ul>'
        )
        before = f"（上接第{n-1}版）" if n > 1 else ""
        onward = f"（下转第{n+1}版）" if n < count else ""
        paragraph = f"隔离样本第{n}段" * 30 + "。"
        files[article] = (
            f'<title>{TITLE}_杭州日报</title><iframe src="{listing}"></iframe>'
            f'<div class="article-detail"><div class="head"><h1>{TITLE}</h1><p>{ISSUE}</p></div>'
            f'<div class="content"><p>{TITLE}</p><p>{before}</p><p>{paragraph}{onward}</p></div></div>'
        )
    files[INDEX] = f'<ul class="pages-list">{catalog}</ul>'
    return files


def reader(files):
    def load(url):
        assert url.startswith(BASE)
        return files[url.removeprefix(BASE)].encode()

    return load


@pytest.mark.parametrize("count", [2, 3, 4])
def test_chain(count):
    visited = []
    read = reader(fixtures(count))

    def logged(url):
        visited.append(url)
        return read(url)

    result = join_issue(ISSUE, TITLE, 1, logged)
    assert visited[0] == BASE + INDEX and len(visited) == 1 + 3 * count
    assert len(result.paragraphs) == count
    assert "隔离样本" not in repr(result) + str(result.metadata())
    for i, line in enumerate(result.paragraphs, 1):
        assert line.origins == ((i, 3),)
        assert line.text == f"隔离样本第{i}段" * 30 + "。"


def test_exact_overlap_retains_both_source_positions():
    files = fixtures()
    files[FIRST] = files[FIRST].replace("（下转", "</p><p>重合段。（下转")
    files[SECOND] = files[SECOND].replace("（上接第1版）", "（上接第1版）重合段。</p><p>重合段！")
    result = join_issue(ISSUE, TITLE, 1, reader(files))
    assert len(result.paragraphs) == 4
    assert result.paragraphs[1].origins == ((1, 4), (2, 2))
    assert result.paragraphs[2].text == "重合段！"


@pytest.mark.parametrize(
    ("name", "old", "new"),
    [
        (INDEX, "page_detail_1_20270101A02.html", "https://other.example/a"),
        (LIST, SECOND, "../" + SECOND),
        (LIST, SECOND, SECOND + "?query"),
        (LIST, "</ul>", f'<li><a href="{SECOND}">{TITLE}</a></li></ul>'),
        (LIST, "第A02版", "第A03版"),
        (LIST, TITLE, TITLE + "附录"),
        (SECOND, "_杭州日报", "_其他日报"),
        (SECOND, "2027-01-01", "2027-01-02"),
        (SECOND, f"{TITLE}</h1>", "异题</h1>"),
        (SECOND, LIST, "article_list_1_20270101A01.html"),
        (SECOND, "（上接第1版）", ""),
        (SECOND, "上接第1版", "上接第3版"),
        (SECOND, "。</p>", "…</p>"),
        (SECOND, "。</p>", "。（下转第1版）</p>"),
        (SECOND, "。</p>", "。（下转第2版）</p>"),
        (SECOND, "。</p>", "。（下转第3版）</p>"),
        (SECOND, "。</p>", "。会员专享</p>"),
        (SECOND, "<p>隔离", "<p hidden>隔离"),
        (FIRST, "（下转第2版）", "（下转第2版）尾随内容"),
        (FIRST, "下转第2版", "转至A02版"),
        (FIRST, "下转第2版", "下转第1版"),
    ],
)
def test_unsafe_or_ambiguous_page_never_returns_partial_text(name, old, new):
    files = fixtures()
    assert old in files[name]
    files[name] = files[name].replace(old, new)
    result = review(ISSUE, TITLE, 1, reader(files))
    assert result["status"] == "isolated"
    assert set(result) == {"status", "reason"}
    assert result["reason"] != "unavailable"


def test_bound_missing_and_oversize():
    assert review(ISSUE, TITLE, 1, reader(fixtures(5)))["reason"] == "limit"
    files = fixtures()
    del files[SECOND]
    assert review(ISSUE, TITLE, 1, reader(files))["reason"] == "unavailable"
    files[SECOND] = "A" * (MAX_BYTES + 1)
    assert review(ISSUE, TITLE, 1, reader(files))["reason"] == "size"
