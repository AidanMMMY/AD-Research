from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.services.llm.minimax_provider import MiniMaxProvider


@pytest.fixture
def client(monkeypatch):
    sdk = Mock()
    monkeypatch.setattr("app.services.llm.minimax_provider.OpenAI", sdk)
    monkeypatch.setenv("MINIMAX_CN_API_KEY", "test-only")
    monkeypatch.setenv("MINIMAX_MODEL", "minimax-m3")
    provider = MiniMaxProvider()
    assert sdk.call_args.kwargs["max_retries"] == 0
    assert sdk.call_args.kwargs["base_url"] == "https://api.minimax.cn/v1"
    return provider, sdk.return_value.chat.completions.create


def respond(create, text, reason):
    create.return_value = SimpleNamespace(
        model="MiniMax-M3",
        usage=SimpleNamespace(prompt_tokens=20, completion_tokens=7),
        choices=[SimpleNamespace(finish_reason=reason, message=SimpleNamespace(content=text))],
    )


def test_m3_usage_and_bounds(client, caplog):
    provider, create = client
    respond(create, "<think>private</think>有效回答", "stop")
    with caplog.at_level("INFO"):
        assert provider.complete("private prompt", max_tokens=64) == "有效回答"
    assert create.call_args.kwargs["model"] == "MiniMax-M3"
    assert create.call_args.kwargs["max_tokens"] == 1088
    assert "input_tokens=20 output_tokens=7" in caplog.text
    assert "private" not in caplog.text


@pytest.mark.parametrize(
    ("text", "reason"), [("partial", "length"), ("  ", "stop"), ("<think>unfinished", "stop")]
)
def test_m3_rejects_incomplete_output(client, text, reason):
    provider, create = client
    respond(create, text, reason)
    with pytest.raises(RuntimeError):
        provider.chat([{"role": "user", "content": "hello"}])
    create.assert_called_once()
