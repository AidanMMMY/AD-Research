"""Offline fixtures with no publisher prose or network."""

import pytest

from scripts.cn_press_current_pilot import channels, check


def fixture(tail="。"):
    prose = "本报讯 这是隔离测试生成的样本文本" * 6
    return f"""<title>测试_杭州日报</title><div class="article-detail">
    <div class="head"><h1>测试</h1><p>2027-01-01</p></div>
    <div class="content"><p>{prose}。</p><p>{prose}。</p><p>{prose}{tail}</p></div></div>"""


def test_previous_channels():
    assert channels() == {
        "人民网北京": "http://bj.people.com.cn/",
        "新华网上海": "http://sh.news.cn/index.htm",
    }


@pytest.mark.parametrize("tail", ["（下转第2版）", "（上接第1版）", "转至A07版", "接上第二页"])
def test_long_splits_stay_isolated(tail):
    row = check("hz1", fixture(tail).encode())
    assert row["status"] == "split" and row["chars"] > 240
    assert "这是隔离" not in str(row)


@pytest.mark.parametrize("change", ["2027-01-02", "hidden", "付费", "上文…"])
def test_no_dates_hidden_restrictions_or_unfinished(change):
    source = fixture()
    if change == "hidden":
        source = source.replace("<p>", "<p hidden>")
    elif change.startswith("2027"):
        source = source.replace("2027-01-01", change)
    else:
        source = fixture(change)
    assert check("hz1", source.encode())["status"] == "unverified"


def test_region_dispatch():
    data = (
        fixture()
        .replace("测试_杭州日报", "浙江日报")
        .replace("<h1>", '<h1 class="main-article-title">')
        .replace(
            '<div class="content">',
            '<div id="ozoom" class="main-article-con"><input sourceid="浙江日报2027-01-0100011"><founder-content>',
        )
        .replace("</p></div></div>", "</p></founder-content></div></div>")
    )
    result = check("zj", data.encode())
    assert result["status"] == "bounded" and result["own_dispatch"]
