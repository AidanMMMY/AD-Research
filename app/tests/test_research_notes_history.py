"""Read-only access to archived research must be owner-scoped and work offline."""

from datetime import date, datetime
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_user, get_db
from app.core.database import Base
from app.main import app
from app.models.etf import ETFInfo
from app.models.etl import Signal
from app.models.research import ResearchNote
from app.schemas.auth import UserResponse


@pytest.fixture
def history():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_current_user] = lambda: UserResponse(
            id=1, username="reader", role="user"
        )
        try:
            with (
                patch("app.api.v1.research._ai_is_available", return_value=False),
                patch("app.services.research_service.get_llm_provider", side_effect=AssertionError),
                TestClient(app) as client,
            ):
                yield db, client
        finally:
            app.dependency_overrides.pop(get_current_user)
            app.dependency_overrides.pop(get_db)
    engine.dispose()


def _note(code, content, owner=1, kind="manual"):
    return ResearchNote(
        user_id=owner,
        instrument_code=code,
        content=content,
        note_type=kind,
        created_at=datetime(2026, 8, 3),
    )


def test_history_filters_before_pagination_and_reads_offline(history):
    db, client = history
    db.add(ETFInfo(code="510300.SH", name="Example"))
    db.add(_note("510300.SH", "old match"))
    db.add_all(_note("AAPL.US", str(i)) for i in range(50))
    db.add(_note("510300.SH", "other reader", owner=2))
    db.commit()
    url = "/api/v1/research/notes"
    response = client.get(url, params={"symbol": "510300", "limit": 50})
    assert response.status_code == 200
    assert [row["content"] for row in response.json()] == ["old match"]
    assert response.json()[0]["name"] == "Example"
    assert client.get(f"{url}/510300.sh").json() == response.json()
    assert client.get(url, params={"offset": 50}).json() == response.json()
    assert client.get(url, params={"symbol": "510300", "offset": 1}).json() == []
    assert client.get(url, params={"symbol": "510300", "note_type": "other"}).json() == []
    assert client.get(url, params={"offset": -1}).status_code == 422
    assert client.get(url, params={"limit": 0}).status_code == 422
    assert client.post(f"{url}/generate", json={"instrument_code": "510300.SH"}).status_code == 503


def test_crypto_detail_does_not_expose_another_users_notes_or_signals(history):
    db, client = history
    db.add_all([_note("BTCUSDT", "mine"), _note("BTCUSDT", "theirs", owner=2)])
    for index, owner in enumerate([None, 1, 2], start=1):
        db.add(
            Signal(
                strategy_id=index,
                user_id=owner,
                etf_code="BTCUSDT",
                trade_date=date(2026, 8, 3),
                signal_type="HOLD",
            )
        )
    db.commit()
    url = "/api/v1/crypto/BTCUSDT"
    assert [n["content"] for n in client.get(f"{url}/research").json()] == ["mine"]
    assert {s["strategy_id"] for s in client.get(f"{url}/signals").json()} == {1, 2}


def test_offline_research_readers_keep_owner_scope(history):
    from app.models.research import AIChatSession

    db, client = history
    db.add_all([AIChatSession(user_id=1, title="owner"), AIChatSession(user_id=2, title="other")])
    db.commit()
    with (
        patch("app.services.chat_service.get_llm_provider", side_effect=AssertionError),
        patch("app.services.sentiment_service.get_llm_provider", side_effect=AssertionError),
        patch("app.services.sentiment_service.FinnhubProvider", side_effect=AssertionError),
    ):
        base = "/api/v1/research"
        response = client.get(base + "/sentiment/000333.SZ")
        assert response.status_code == 200 and response.json() is None
        sessions = client.get(base + "/chat/sessions").json()
        assert [session["title"] for session in sessions] == ["owner"]
        assert client.get(base + "/chat/sessions/2/messages").json() == []
        assert client.post(base + "/chat/sessions", json={"title":"new"}).status_code == 503


def test_transient_cooldown_does_not_stick():
    from types import SimpleNamespace

    from app.api.v1 import research

    provider = SimpleNamespace(is_available=False)
    with patch.object(research, "_active_llm_provider", return_value=provider):
        assert not research._ai_is_available()
        provider.is_available = True
        assert research._ai_is_available()


def test_note_public_metadata_uses_saved_scope_not_current_model(history):
    db, client = history
    note = _note("AAPL.US", "new", kind="daily_summary")
    note.source_data = {"model": "MiniMax-M4", "latest_date": "2026-12-29", "private": "hidden"}
    db.add_all([note, _note("AAPL.US", "old")])
    db.commit()
    result = client.get("/api/v1/research/notes")
    assert result.status_code == 200 and "hidden" not in result.text
    rows = {row["content"]: row for row in result.json()}
    assert rows["old"]["generation_model"] is None and rows["old"]["quote_date"] is None
    assert rows["new"]["generation_model"] == "MiniMax-M4"
    assert rows["new"]["quote_date"] == "2026-12-29"
