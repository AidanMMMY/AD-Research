"""Offline tests for the separate historical proof store."""

from scripts import cn_press_legacy_pilot as pilot


def test_same_archive_only():
    result = pilot.links(
        '<a href="../../2k/world/2000-1-1/12345.html">a</a>'
        '<a href="https://other.example/2k/world/2000-1-1/12345.html">b</a>'
        '<a href="//news.sina.com.cn/2k/world/2000-1-1/12345.html">a</a>'
    )
    assert result == [*pilot.SEEDS, pilot.HOST + "/2k/world/2000-1-1/12345.html"]


def test_boundary():
    page = (
        "<title>测试_频道</title><font>http://www.sina.com.cn 2000年1月1日 01:04 </font>"
        "<font size=2>刊物</font></center><p><p>首段。</p><p>末段。</p><br>"
        '<p>相关专题：<a href="a">链接</a></p><br><center>'
    )
    state, data = pilot.article(pilot.SEEDS[0], page)
    assert state == "bounded"
    assert data == ("测试", "刊物", "2000-01-01T01:04:00+08:00", "首段。\n末段。")
    for bad in ("末段", "解锁全文。", "下一页。", "<img>。", "登录后。"):
        assert pilot.article(pilot.SEEDS[0], page.replace("末段。", bad))[1] is None
    assert pilot.article(pilot.SEEDS[0], page.replace("1月1日", "2月1日"))[0] == "date"
    assert pilot.article(pilot.SEEDS[0], page.replace("<center>", ""))[0] == "template"
