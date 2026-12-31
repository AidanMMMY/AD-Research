"""Offline Tushare transport contract. Never use the process credential."""

import json
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from app.services import ashare_archive_source as source

START = date(2000, 1, 1)
END = date(2010, 1, 8)


def response(payload, status=200, retry=None):
    return SimpleNamespace(
        status_code=status,
        headers={"Retry-After": retry} if retry else {},
        content=payload if isinstance(payload, bytes) else json.dumps(payload).encode(),
    )


def success(_url, *, json, **kwargs):
    fields = json["fields"].split(",")
    example = {"ts_code": "600000.SH", "vol": 657076.46, "is_open": 0}
    items = [] if json["api_name"] == "suspend_d" else [[example.get(f) for f in fields]]
    return response({"code": 0, "data": {"fields": fields, "items": items, "has_more": False}})


@pytest.fixture
def post(monkeypatch):
    monkeypatch.setattr(source, "get_settings", lambda: SimpleNamespace(tushare_token="fixture"))
    monkeypatch.setattr(source, "_next_request", 0.0)
    monkeypatch.setattr(
        source, "time", SimpleNamespace(monotonic=lambda: 10, sleep=Mock(), time=lambda: 0)
    )
    fake = Mock(side_effect=success)
    monkeypatch.setattr(requests.Session, "post", fake)
    return fake


@pytest.mark.parametrize(
    ("code", "venue"), [("600000.SH", "SSE"), ("000001.SZ", "SZSE"), ("920001.BJ", "BSE")]
)
def test_slice(post, code, venue):
    result = source.fetch(code, START, END)
    assert list(result) == [
        "stock_basic",
        "trade_cal",
        "daily",
        "adj_factor",
        "suspend_d",
        "daily_basic",
    ]
    assert result["daily"][0]["vol"] == 657076.46
    assert result["suspend_d"] == []
    assert result["trade_cal"][0]["is_open"] == 0
    assert {
        "turnover_rate",
        "turnover_rate_f",
        "volume_ratio",
        "circ_mv",
        "pe",
        "pe_ttm",
    } <= result["daily_basic"][0].keys()
    assert post.call_count == 6
    assert [call.args for call in source.time.sleep.call_args_list] == [(2,)] * 5
    window = {"start_date": "20000101", "end_date": "20100108"}
    for api, call in zip(result, post.call_args_list, strict=True):
        assert call.args == ("https://api.tushare.pro",)
        assert not call.kwargs["allow_redirects"] and call.kwargs["verify"]
        body = call.kwargs["json"]
        assert body["api_name"] == api and body["token"] == "fixture"
        expected = {"ts_code": code}
        if api == "trade_cal":
            expected = {"exchange": venue}
        if api != "stock_basic":
            expected.update(window)
        assert body["params"] == expected


@pytest.mark.parametrize(
    ("reply", "reason", "delay"),
    [
        (response(b"fixture", 302), "http:stock_basic:302", 0),
        (response(b"fixture", 429, "430"), "rate:stock_basic:429", 430),
        (response(b"fixture", 503, "Thu, 01 Jan 1970 00:10:00 GMT"), "http:stock_basic:503", 600),
        (response({"code": 2002, "msg": "每小时最多 fixture"}), "rate:stock_basic:2002", 3600),
        (response({"code": 2002, "msg": "没有权限 fixture"}), "permission:stock_basic:2002", 0),
        (response({"code": -1, "msg": "fixture"}), "provider:stock_basic:-1", 0),
        (requests.Timeout("fixture"), "timeout:stock_basic", 60),
        (requests.ConnectionError("fixture"), "transport:stock_basic", 60),
    ],
)
def test_single_attempt_sanitized(post, reply, reason, delay):
    post.side_effect = [reply]
    with pytest.raises(source.ArchiveSourceError) as caught:
        source.fetch("600000.SH", START, END)
    assert str(caught.value) == caught.value.reason == reason
    assert caught.value.cooldown == delay
    assert post.call_count == 1


@pytest.mark.parametrize(
    "payload",
    [
        b'{"code":0,"code":1}',
        b'{"code":0,"x":NaN}',
        b'{"code":0,"x":1e500}',
        b'{"code":0',
        {"code": False, "data": {}},
        {"code": 0, "data": {"fields": ["x"], "items": []}},
        {"code": 0, "data": {"fields": source._FIELDS["stock_basic"].split(","), "items": [[1]]}},
    ],
)
def test_malformed(post, payload):
    post.side_effect = [response(payload)]
    with pytest.raises(source.ArchiveSourceError, match="malformed:stock_basic"):
        source.fetch("600000.SH", START, END)
    assert post.call_count == 1


@pytest.mark.parametrize("change", [{"has_more": True}, {"items": [[]] * 5000}])
def test_capped_slice_stops_midway(post, change):
    data = {"fields": ["exchange", "cal_date", "is_open"], "items": [], **change}
    post.side_effect = [
        success("", json={"fields": source._FIELDS["stock_basic"], "api_name": "stock_basic"}),
        response({"code": 0, "data": data}),
    ]
    with pytest.raises(source.ArchiveSourceError, match="capped:trade_cal"):
        source.fetch("600000.SH", START, END)
    assert post.call_count == 2


@pytest.mark.parametrize(
    ("code", "end"),
    [
        ("600000.SH,600001.SH", END),
        ("600000.US", END),
        ("600000.SH", START - timedelta(days=1)),
        ("600000.SH", date(2010, 2, 1)),
    ],
)
def test_invalid_scope(post, code, end):
    with pytest.raises(source.ArchiveSourceError, match="invalid_scope"):
        source.fetch(code, START, end)
    post.assert_not_called()
