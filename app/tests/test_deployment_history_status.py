from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.v1 import deployments
from app.services import deployment_service


def test_deployment_history_unavailable_is_not_empty(monkeypatch):
    settings = SimpleNamespace(github_token="", github_repo="example/repo")
    monkeypatch.setattr(deployments, "get_settings", lambda: settings)
    with pytest.raises(HTTPException) as exc:
        deployments.api_list_deployments()
    assert exc.value.status_code == 503
    settings.github_token = "test"
    monkeypatch.setattr(deployment_service, "_gh_api", lambda *a, **kw: None)
    with pytest.raises(HTTPException) as exc:
        deployments.api_list_deployments()
    assert exc.value.status_code == 502

    def empty(path, params):
        assert path == "/workflows/deploy.yml/runs"
        assert "event" not in params
        return {"workflow_runs": []}

    monkeypatch.setattr(deployment_service, "_gh_api", empty)
    assert deployments.api_list_deployments() == []
