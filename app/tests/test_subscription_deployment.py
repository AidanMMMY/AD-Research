"""Check the production defaults without loading any deployment credentials."""

import re
from pathlib import Path

import pytest

from app.services.llm import trial
from app.services.llm.minimax_provider import subscription_model


@pytest.mark.parametrize("service", ["backend", "rollout"])
def test_subscription_routes_during_rollout(service, monkeypatch):
    compose = Path("deploy/aliyun-ecs/docker-compose.yml").read_text()
    block = re.split(r"^  [a-z-]+:$", compose.split(f"\n  {service}:\n")[1], flags=re.M)[0]
    for key, default in re.findall(
        r"^      (MINIMAX_SUBSCRIPTION_\w+_MODEL): \$\{\1:-([^}]+)\}", block, re.M
    ):
        monkeypatch.setenv(key, default)
    monkeypatch.setattr(trial, "workflows", lambda: True)
    for kind in (
        "rating",
        "news_summary",
        "summary",
        "report_summary",
        "research",
        "report_edit",
        "article",
        "chat",
        "digest",
        "translate",
    ):
        monkeypatch.setattr(trial, "request_kind", lambda role=kind: role)
        assert subscription_model() == (
            "DeepSeek-Flash" if kind == "rating" else
            "MiniMax-M4" if kind in {"research", "report_edit"} else "MiniMax-M3.1-Flash"
        )
    assert subscription_model("ko") == "DeepSeek-Flash"
    if service == "rollout":
        assert 'ENABLE_SCHEDULER: "false"' in block
