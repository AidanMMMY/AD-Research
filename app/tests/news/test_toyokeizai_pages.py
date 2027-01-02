"""Isolated anonymous-page fixtures. No network client or scheduler."""

from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import pytest

from app.services.news.toyokeizai_pages import Snapshot, inspect_chain

PATH = "/articles/-/5678"
URL = "https://toyokeizai.net" + PATH
DATE = "2027-01-02T11:00:00+09:00"
TITLE = "港湾の需要"
LEAD = "観測された数値は将来の注文を保証するものではありません。" * 3


def snapshot(suffix, body):
    url = URL + suffix
    html = f"""<html><head><title>{TITLE} | 季刊</title><link rel="canonical" href="{url}">
    <meta property="article:published_time" content="{DATE}"><meta property="article:modified_time" content="{DATE}"></head>
    <body><main class="l-main"><article class="l-article"><h1 class="article-heading__ttl">{TITLE}</h1>
    <time class="article-heading__date" datetime="{DATE}"></time>{body}</article></main></body></html>"""
    return Snapshot(url, html, 200, "text/html", False)


@pytest.fixture
def story():
    row = SimpleNamespace(
        source="zhm_toyokeizai",
        title=TITLE + " | 季刊",
        url=URL,
        body=LEAD,
        published_at=datetime(2027, 1, 2, 2),
    )
    pages = [
        snapshot(
            "",
            f"""<div class="article-heading__main --summary"></div>
    <p class="m-summary__txt"><a href="{PATH}?display=b">{LEAD}</a></p>
    <a class="c-btn --read --main" href="{PATH}?display=b">続きを読む</a>""",
        )
    ]
    for i in (1, 2, 3):
        body = '<div class="article-body">'
        for j in (1, 2, 3):
            body += f'<div class="page-divide" id="page-number-{j}">{j}/3 PAGES</div>'
            if i != j:
                continue
            if j == 1:
                body += '<div class="article-index">'
                for k in (1, 2, 3):
                    href = ("" if k == 1 else f"?page={k}") + f"#toc{k}-5678"
                    body += f'<a class="article-index__link" href="{href}">試験{k}</a>'
                body += "</div>"
            body += f'<h2 id="toc{i}-5678">試験{i}</h2><p>第{i}回の説明です。</p><p>{LEAD}</p>'
            if j < 3:
                body += f'<div class="lead-heading"><a class="lead-heading__link" href="{PATH}?page={j+1}">次ページ</a></div>'
        body += '<div id="gtm_end_of_article"></div></div>'
        pages.append(snapshot("?display=b" if i == 1 else f"?page={i}", body))
    return row, pages


def test_assemble_only_after_all_pages(story):
    row, pages = story
    for i in (1, 2, 3):
        part = inspect_chain(row, pages[:i], budget=4)
        assert part.state == "incomplete" and part.next_url == pages[i].url and part.text is None
    done = inspect_chain(row, pages, budget=4)
    assert done.state == "complete" and done.pages == 3 and done.next_url is None
    assert done.text == "\n\n".join(f"試験{i}\n\n第{i}回の説明です。\n\n{LEAD}" for i in (1, 2, 3))


@pytest.mark.parametrize(
    "i,old,new",
    [
        (0, "続きを読む", "有料会員"),
        (0, LEAD, "違う説明"),
        (0, PATH + "?display=b", "https://example.org/"),
        (1, "?page=2#toc2", "?page=3#toc2"),
        (1, "1/3 PAGES", "1/4 PAGES"),
        (1, "</head>", '<script>{"isAccessibleForFree":false}</script></head>'),
        (2, PATH + "?page=3", PATH + "?page=1"),
        (2, PATH + "?page=3", "https://example.org/news"),
        (2, DATE, "2027-01-02T11:10:00+09:00"),
        (2, TITLE, "別記事"),
        (2, 'id="toc2-5678"', 'id="toc2-5679"'),
        (2, "<p>", "<p hidden>"),
        (2, "<p>", "<p>ログイン"),
        (3, "gtm_end_of_article", "footer"),
        (3, "</html>", ""),
        (3, "<p>", "<table></table><p>"),
    ],
)
def test_mismatch_never_yields_a_partial_body_or_untrusted_link(story, i, old, new):
    row, pages = story
    assert old in pages[i].html
    pages[i] = replace(pages[i], html=pages[i].html.replace(old, new))
    review = inspect_chain(row, pages, budget=4)
    assert review.text is None and review.next_url is None


def test_budget_redirect_order_and_partial_response(story):
    row, pages = story
    assert inspect_chain(row, pages[:2], budget=3).state == "budget"
    for page in (pages[3], replace(pages[2], status=206), replace(pages[2], redirected=True)):
        review = inspect_chain(row, [*pages[:2], page], budget=4)
        assert review.state == "response" and not review.text and not review.next_url
