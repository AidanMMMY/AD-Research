from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.v1 import research as api
from app.core.database import Base
from app.services.llm import kimi_chat as chat


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(chat, "PATH", tmp_path / "chat.db")
    monkeypatch.setattr(chat, "SECRET", tmp_path / "dummy")
    monkeypatch.setenv("KIMI_MEMBER_CHAT", "1")
    chat.SECRET.write_text("fixture")
    chat.provision()
    remote = Mock(
        return_value=httpx.Response(
            200,
            json={
                "model": chat.MODEL,
                "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
                "choices": [{"finish_reason": "stop", "message": {"content": "测试答复"}}],
            },
        )
    )
    monkeypatch.setattr(chat, "_send", remote)
    return remote


def invoke():
    return chat.reply([{"role": "user", "content": "测试"}], "指令", uuid4())


def test_scoped_endpoints(sandbox, monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    app = FastAPI()
    app.include_router(api.router)
    monkeypatch.setattr(api.trial, "enabled", lambda: True)
    monkeypatch.setattr(api.trial, "owner", lambda _: False)

    def database():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[api.get_db] = database
    with TestClient(app) as c:
        assert c.get("/ai/status?assistant=true").status_code in (401, 403)
        actor = SimpleNamespace(id=1, role="user", is_active=True)
        app.dependency_overrides[api.get_current_user] = lambda: actor
        assert c.get("/ai/status?assistant=true").json()["model"] == chat.MODEL
        assert c.get("/ai/status").json()["state"] == "restricted"

        def create():
            return c.post("/chat/sessions", json={"assistant": True}).json()["id"]

        first = create()
        path = f"/chat/sessions/{first}/messages"
        payload = {"content": "测试问题", "assistant_request": str(uuid4())}
        actor.id = 2
        other = create()
        assert c.post(path, json=payload).status_code == 404
        assert not sandbox.called
        actor.id = 1
        assert c.post(path, json=payload).json()["content"] == "测试答复"
        assert c.post(path, json=payload).status_code == 503
        assert sandbox.call_count == 1
        body = sandbox.call_args.args[1]
        assert body["model"] == chat.MODEL and body["max_completion_tokens"] == 4096
        assert [x["role"] for x in body["messages"]] == ["system", "user"]
        assert [x["role"] for x in c.get(path).json()] == ["user", "assistant"]
        actor.id = 2
        payload.update(assistant_request=str(uuid4()), content="新问题")
        streamed = c.post(f"/chat/sessions/{other}/messages/stream", json=payload)
        assert "event: done" in streamed.text and sandbox.call_count == 2
        assert "测试问题" not in str(sandbox.call_args)
        with closing(chat._open()) as db:
            assert db.execute("select sum(debit) from chat_calls").fetchone() == (1200,)
    engine.dispose()


def test_reserved_once_and_rollover(sandbox):
    now = int(datetime(2026, 12, 30, 23, 59, tzinfo=chat.SH).timestamp())

    def reserve(_):
        try:
            chat._reserve(str(uuid4()), now, chat.DAILY)
            return True
        except chat.ChatUnavailable:
            return False

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(reserve, range(8))) == 1
    with closing(chat._open()) as db, db:
        with pytest.raises(chat.ChatUnavailable, match="预算"):
            chat._limits(db, now, 1)
        assert chat._limits(db, now + 180, 1) == "2026-12-31"
        db.execute("update chat_calls set debit=?", (chat.MONTHLY,))
        with pytest.raises(chat.ChatUnavailable, match="预算"):
            chat._limits(db, now + 180, 1)
        assert chat._limits(db, now + 86460, 1) == "2027-01-01"


@pytest.mark.parametrize("failure", ["timeout", "quota", "model", "empty", "usage"])
def test_no_fallback(sandbox, failure):
    if failure == "timeout":
        sandbox.side_effect = httpx.ReadTimeout("offline")
    elif failure == "quota":
        sandbox.return_value = httpx.Response(429, headers={"Retry-After": "3600"})
    else:
        data = sandbox.return_value.json()
        if failure == "model":
            data["model"] = "other"
        elif failure == "usage":
            data["usage"]["completion_tokens"] = 9000
        else:
            data["choices"][0]["message"]["content"] = ""
        sandbox.return_value = httpx.Response(200, json=data)
    with pytest.raises(chat.ChatUnavailable):
        invoke()
    with pytest.raises(chat.ChatUnavailable):
        invoke()
    assert sandbox.call_count == 1
    with closing(chat._open()) as db:
        debit, reserved = db.execute("select debit,reserved from chat_calls").fetchone()
        assert debit == (600 if failure == "empty" else reserved)


def test_storage_loss_and_disable(sandbox, monkeypatch):
    monkeypatch.setenv("KIMI_MEMBER_CHAT", "0")
    with pytest.raises(chat.ChatUnavailable):
        invoke()
    monkeypatch.setenv("KIMI_MEMBER_CHAT", "1")
    chat.PATH.unlink()
    with pytest.raises(chat.ChatUnavailable):
        invoke()
    assert not sandbox.called and not chat.PATH.exists()
