"""Synthetic publications. No third-party article text or network."""

import pytest

from app.services.news.print_continuation import Hold
from scripts.cn_print_probe import PAPERS, probe, reader
from scripts.test_cn_press_join import ISSUE, TITLE, fixtures
from scripts.test_cn_press_join import reader as read_fixture


def test_continuation_from_catalog():
    row = probe("hz", ISSUE, 1, TITLE, read_fixture(fixtures()))
    assert row["status"] == "joined_for_review" and len(row["sections"]) == 2


def sample(key="hn", extra="", alt="", title=TITLE):
    paper, root, *_ = PAPERS[key]
    base = root + "2027-01/01/"
    day = "2027年01月01日"
    path = "content_1_42.htm" if key == "xs" else "content_42.htm?div=-1"
    directory = f"<title>{paper}</title>{day}<a href='{path}'>{TITLE}</a>" + alt
    headline = {"xs": paper + "数字报-" + title, "nb": paper, "hn": title + "-----" + paper}[key]
    body = "<p>" + ("独立的模拟段落" * 25) + "。</p>"
    body = body * 3 + extra
    if key == "xs":
        body = f"<founder-content>{body}</founder-content>"
    if key == "nb":
        body = f"<table class='content_tt'><tr><td class='content_tt'>{body}</td></tr></table>"
    article = f"<title>{headline}</title>{day}<a href='node_1.htm'></a><p class='title1'>{title}</p><div id='ozoom'>{body}</div>"
    return {base + "node_1.htm": directory.encode(), base + path: article.encode()}


@pytest.mark.parametrize("key", ["xs", "hn", "nb"])
def test_headline_in_same_edition_only(key):
    row = probe(key, ISSUE, 1, TITLE, sample(key).__getitem__)
    assert row["status"] == "bounded_for_review" and row["paragraphs"] == 3
    assert "独立" not in str(row)


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"extra": "<p>（下转第2版）</p>"}, "split"),
        ({"extra": "<p hidden>不可见</p>"}, "hidden"),
        ({"extra": "<table><tr><td>图注</td></tr></table>"}, "mixed_content"),
        ({"title": "另一个标题"}, "title"),
        ({"alt": f"<a href='content_99.htm?div=-1'>{TITLE}</a>"}, "ambiguous_or_missing"),
    ],
)
def test_isolated(kwargs, reason):
    row = probe("hn", ISSUE, 1, TITLE, sample(**kwargs).__getitem__)
    assert row["status"] == "isolated" and row["reason"] == reason


@pytest.mark.parametrize(
    "path", ["../other.htm", "https://elsewhere.example/report.htm", "inside.pdf", "test.htm?foo=1"]
)
def test_no_request(path):
    base = "https://example.invalid/paper/"
    with pytest.raises(Hold, match="off_issue"):
        reader(base)(base + path)


@pytest.mark.parametrize(
    "policy,reason",
    [
        (b"User-agent: *\nDisallow: /", "robots"),
        (b"User-agent: *\nCrawl-delay: 10", "crawl_policy"),
        (b"User-agent: *\nAllow: /", None),
    ],
)
def test_online_path(monkeypatch, policy, reason):
    import requests

    files = sample()
    calls = []

    def get(self, url, **kw):
        calls.append(url)
        assert not self.trust_env and not kw["allow_redirects"]
        r = requests.Response()
        r.status_code = 200
        rules = url.endswith("/robots.txt")
        r.headers["Content-Type"] = "text/plain" if rules else "text/html"
        r._content = policy if rules else files[url]
        r._content_consumed = True
        return r

    monkeypatch.setattr(requests.Session, "get", get)
    monkeypatch.setattr("scripts.cn_print_probe.time.sleep", lambda _: None)
    row = probe("hn", ISSUE, 1, TITLE)
    assert row.get("reason") == reason
    assert calls[1:] == ([] if reason else list(files))
