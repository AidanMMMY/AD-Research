"""Offline discovery fixtures; no web requests or database."""

from collections import Counter
from datetime import datetime

import pytest

from scripts.cn_party_catalog import catalog, discover


def test_distinct_levels_sources_and_stale_links_are_never_enabled():
    rows = catalog()
    assert len(rows) == len({x["province"] for x in rows}) == len({x["paper"] for x in rows}) == 31
    assert Counter(r["status"] for r in rows) == {
        "directory_only": 28,
        "robots_disallowed": 1,
        "redirect_shell": 1,
        "one_bounded_sample": 1,
    }
    assert all(datetime.fromisoformat(x["checked_at"]).utcoffset() for x in rows)
    assert not any(r["auto_admit"] or r["rights_verified"] or r["channel_url"] for r in rows)
    assert sum(r["directory_hosts_differ"] for r in rows) == 20
    papers = {r["province"]: r for r in rows}
    assert papers["江苏"]["paper"] == "新华日报"
    assert papers["浙江"]["site_url"] != papers["浙江"]["edition_url"]
    assert papers["重庆"]["directory_url"] != papers["重庆"]["edition_url"]
    assert papers["上海"]["paper"] == "解放日报"
    assert papers["山东"]["paper"] == "大众日报"
    assert papers["广东"]["paper"] == "南方日报"


def fixture(link):
    return ('<meta charset="utf-8"><title>报刊导航</title>' + link).encode()


def test_mastheads_are_exact_and_changes_require_review():
    rows = catalog()
    links = "".join(f'<a href="{r["directory_url"]}">{r["paper"]}</a>' for r in reversed(rows))
    unchanged = discover(fixture(links))
    assert all(r["comparison"] == "unchanged" for r in unchanged)
    new = discover(
        fixture(
            '<a href="https://example.org/">北 京 日 报</a><a href="http://example.org/">天津日报海外版</a>'
        )
    )
    assert (
        len(new) == 31 and new[0]["comparison"] == "changed" and new[1]["comparison"] == "missing"
    )
    assert new[0]["candidate_url"] != rows[0]["directory_url"] and rows == catalog()


@pytest.mark.parametrize(
    "url", ["//other.org/", "javascript:abc", "http://user@example.org/", "http://invalid:broken"]
)
def test_unsafe_or_ambiguous(url):
    assert discover(fixture(f'<a href="{url}">北京日报</a>'))[0]["candidate_url"] is None
    double = (
        '<a href="https://example.org/1">北京日报</a><a href="https://example.org/2">北京日报</a>'
    )
    assert discover(fixture(double))[0]["comparison"] == "review"


def test_malformed_input():
    with pytest.raises(ValueError):
        discover(b"<html>ok</html>")
