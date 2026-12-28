"""Saved strategy flows against the real router and a disposable in-memory database."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_user, get_db
from app.api.v1.strategies import router
from app.models.etl import StrategyConfig


@pytest.fixture
def strategies():
    # TestClient executes synchronous routes on worker threads.
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    StrategyConfig.__table__.create(engine)
    user = SimpleNamespace(id=701)

    def database():
        with Session(engine) as session:
            yield session

    app = FastAPI()
    app.include_router(router, prefix="/strategies")
    app.dependency_overrides[get_db] = database
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        with TestClient(app) as client:
            yield client, user
    finally:
        engine.dispose()


def test_config_create_and_update_return_owner_scoped_saved_record(strategies):
    client, owner = strategies
    payload = {"name": "Baseline", "strategy_type": "momentum", "params": {"lookback": 7}}
    response = client.post("/strategies", json=payload)
    assert response.status_code == 201
    path = f"/strategies/{response.json()['id']}"
    assert client.get(path).json() == response.json()
    second = client.post("/strategies", json={**payload, "params": {"lookback": 21}})
    assert second.status_code == 201
    assert second.json()["id"] != response.json()["id"]
    changed = client.put(path, json={"is_active": False})
    assert changed.status_code == 200
    assert changed.json()["is_active"] is False
    assert client.get(path).json() == changed.json()

    owner.id = 702
    assert client.get("/strategies").json()["items"] == []
    assert client.get(path).status_code == 404
    assert client.put(path, json={"is_active": True}).status_code == 404
    owner.id = 701
    assert client.get(path).json() == changed.json()
    assert len(client.get("/strategies").json()["items"]) == 2


def test_bad_config_never_commits_or_hides_a_saved_change(strategies):
    client, _ = strategies
    payload = {"name": "Sample", "strategy_type": "invalid-template", "params": {}}
    assert client.post("/strategies", json=payload).status_code == 422
    assert client.get("/strategies").json()["items"] == []
    payload["strategy_type"] = "momentum"
    row = client.post("/strategies", json=payload).json()
    path = f"/strategies/{row['id']}"
    for patch in (
        {"strategy_type": "unknown"},
        {"params": None},
        {"is_active": None},
        {"name": None},
    ):
        assert client.put(path, json=patch).status_code == 422
        assert client.get(path).json() == row
