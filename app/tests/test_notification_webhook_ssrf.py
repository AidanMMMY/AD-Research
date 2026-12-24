"""SSRF guard tests for notification webhooks (audit 2026-08-06)."""

from unittest.mock import Mock

import httpx
import pytest

from app.models.notification import NotificationConfig
from app.services import notification_service as ns
from app.services.notification_service import _validate_webhook_url


def _dns(*addresses):
    return [(None, None, None, "", (ip, 0)) for ip in addresses]


@pytest.fixture(autouse=True)
def resolver(monkeypatch):
    lookup = Mock(return_value=_dns("8.8.8.8"))
    monkeypatch.setattr(ns.socket, "getaddrinfo", lookup)
    return lookup


@pytest.fixture(autouse=True)
def transport(monkeypatch):
    send = Mock(return_value=httpx.Response(200))
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", send)
    monkeypatch.setattr(ns.requests, "post", Mock(side_effect=AssertionError("unexpected network")))
    return send


def test_accepts_public_https_webhook():
    _validate_webhook_url("https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc")


def test_accepts_public_http_webhook():
    _validate_webhook_url("http://example.com/hook")


def test_rejects_non_http_scheme():
    with pytest.raises(ValueError):
        _validate_webhook_url("file:///etc/passwd")
    with pytest.raises(ValueError):
        _validate_webhook_url("ftp://example.com/hook")


def test_rejects_localhost():
    with pytest.raises(ValueError):
        _validate_webhook_url("http://localhost:8000/hook")
    with pytest.raises(ValueError):
        _validate_webhook_url("http://127.0.0.1/hook")


def test_rejects_private_ipv4():
    for url in (
        "http://10.0.0.5/hook",
        "http://172.16.0.1/hook",
        "http://192.168.1.1/hook",
        "http://169.254.169.254/latest/meta-data/",
        "http://100.100.100.200/latest/meta-data/",
    ):
        with pytest.raises(ValueError):
            _validate_webhook_url(url)


def test_rejects_private_ipv6():
    with pytest.raises(ValueError):
        _validate_webhook_url("http://[::1]/hook")
    with pytest.raises(ValueError):
        _validate_webhook_url("http://[fc00::1]/hook")


def test_rejects_dotlocal_hostname():
    with pytest.raises(ValueError):
        _validate_webhook_url("http://myhost.local/hook")


@pytest.mark.parametrize(
    "url",
    [
        "http://[::ffff:127.0.0.1]/",
        "http://[::ffff:100.100.100.200]/",
        "https://[::ffff:a9fe:a9fe]/",
        "https://[ff02::1]/",
        "http://224.0.0.1/",
        "https://user:pass@example.org/",
        "https://example.org:65536/",
        "https://localhost./",
    ],
)
def test_non_public_and_ambiguous_destinations_rejected(url, transport):
    with pytest.raises(ValueError):
        ns._post_webhook(url, {}, 5)
    transport.assert_not_called()


@pytest.mark.parametrize(
    "addresses",
    [
        (),
        ("8.8.8.8", "127.0.0.1"),
        ("::ffff:169.254.169.254",),
        ("100.100.100.200",),
    ],
)
def test_all_answers_must_be_public(resolver, transport, addresses):
    resolver.return_value = _dns(*addresses)
    with pytest.raises(ValueError):
        ns._post_webhook("https://example.org/hook", {}, 5)
    transport.assert_not_called()


@pytest.mark.parametrize("address", ["8.8.8.8", "2001:4860:4860::8888"])
def test_dns_pinned_with_original_tls_and_host(resolver, transport, address):
    resolver.side_effect = [_dns(address), _dns("127.0.0.1")]
    url = "https://example.org:8443/webhook/send?signature=A%2FB%3D"
    assert ns._post_webhook(url, {"text": "hello"}, 5) == 200
    resolver.assert_called_once()
    transport.assert_called_once()
    request = transport.call_args.args[0]
    assert request.url.host == address
    assert request.url.port == 8443
    assert request.headers["Host"] == "example.org:8443"
    assert request.extensions["sni_hostname"] == "example.org"
    assert request.url.raw_path == b"/webhook/send?signature=A%2FB%3D"


@pytest.mark.parametrize("destination", ["http://127.0.0.1", "https://example.org/hook"])
def test_all_send_paths_revalidate_and_never_redirect(db_session, transport, destination):
    svc = ns.NotificationService(db_session)
    config = {"platform": "wechat", "webhook_url": destination}
    row = NotificationConfig(channel_type="webhook", config_json=config)
    transport.return_value = httpx.Response(
        307, headers={"Location": "http://127.0.0.1/"}, text="internal response"
    )
    result = svc._send_webhook(config, None, test=True)
    assert not result["success"] and "internal response" not in result["error"]
    assert not svc._send_etl_alert_to_config(row, "job", "failure")
    assert not svc._send_etl_message_to_config(row, "job", "done")
    assert transport.call_count == (3 if destination.startswith("https") else 0)


@pytest.mark.parametrize(
    "platform,field",
    [
        ("wechat_work", "msgtype"),
        ("feishu", "msg_type"),
        ("dingtalk", "msgtype"),
    ],
)
def test_approved_channels_use_checked_transport_for_ops(db_session, transport, platform, field):
    import json

    svc = ns.NotificationService(db_session)
    row = NotificationConfig(
        channel_type=platform,
        config_json={"webhook_url": "https://example.org/hook"},
    )
    assert svc._send_etl_alert_to_config(row, "daily", "failure")
    assert svc._send_etl_message_to_config(row, "daily", "success")
    assert transport.call_count == 2
    for call in transport.call_args_list:
        request = call.args[0]
        assert request.url.host == "8.8.8.8"
        assert json.loads(request.content)[field] == "text"
