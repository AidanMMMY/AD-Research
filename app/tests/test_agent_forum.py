import json
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker

from app.models.digest import OpportunityEdition
from app.models.user import User
from app.services.agent_forum import automation
from app.services.agent_forum import discussion as protocol
from app.services.agent_forum import service as forum
from app.services.llm import trial

OWNER = SimpleNamespace(id=33)
OTHER = SimpleNamespace(id=34, role="admin")
TITLE = "演唱会与老酒楼的周末"
WORDS = [
    "是否有客人仅为演出而来，餐饮可能只是门票附带的体验。",
    "另一种解释是聚餐本身已有吸引力，演出仅为活动助兴。",
    "只看这篇标题无法判断顾客的主要目的，需要比较活动安排。",
    "我撤回对顾客主要目的的猜测，先核查购票规则和餐饮安排。",
]


@pytest.fixture
def setup_forum(db_session, monkeypatch):
    db = db_session
    for key, value in [
        ("M3_TRIAL_USER_ID", "33"),
        ("M3_WORKFLOWS_ENABLED", "1"),
        ("MINIMAX_CN_API_KEY", "sk-" + "cp-fixture"),
        ("ALLOY_PERSONAL_TEXT_BACKEND", "minimax"),
        ("AGENT_FORUM_ENABLED", "1"),
    ]:
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(forum, "SessionLocal", sessionmaker(bind=db.get_bind(), autoflush=False))
    db.add(User(id=33, username="local", password_hash="unused", role="user"))
    item = {"title": TITLE, "source": "sample", "id": 5, "date": "2025-01-01T13:00:00+00:00"}
    db.add(
        OpportunityEdition(
            period="field",
            cutoff=date(2025, 1, 5),
            payload={
                "desks": {
                    "culture": {
                        "name": "文化",
                        "state": "conflict",
                        "question": "消费者会回访吗？",
                        "items": [
                            item,
                            item,
                            {**item, "id": 10, "date": "2030-02-01T01:00:00+00:00"},
                        ],
                    }
                },
                "open": [item],
                "emerging": [{"term": "歌手", "items": [item]}],
            },
        )
    )
    db.commit()
    state = {}

    def set_value(key, value, nx=False, **_):
        if nx and key in state:
            return False
        state[key] = value
        return True

    redis = SimpleNamespace(get=state.get, set=set_value)
    monkeypatch.setattr(automation, "get_redis_client", lambda: redis)
    calls = []

    def respond(self, prompt, **kw):
        calls.append((self.model, json.loads(prompt)))
        self.forum_usage = {
            "at": 100,
            "model": self.model,
            "input": 222,
            "output": 111,
            "http": 200,
            "result": "ok",
        }
        return json.dumps(
            {
                "source": 1,
                "quote": "演唱会与老酒楼",
                "body": WORDS[(len(calls) - 1) % 4],
                "next": "是否有现场调查？",
            }
        )

    monkeypatch.setattr(protocol.MiniMaxProvider, "complete", respond)
    return db, calls


def view(db, user=OWNER):
    db.expire_all()
    return forum.board(db, user)


def start(db):
    board = view(db)
    key = board["choices"][0]["id"]
    return key, forum.command(db, OWNER, key, "open", 0)


def test_round_and_visibility(setup_forum):
    db, calls = setup_forum
    key, seq = start(db)
    assert not forum.command(db, OWNER, key, "open", 0)
    assert not calls
    forum.run(key, seq)
    forum.run(key, seq)
    assert [c[0] for c in calls] == [
        "MiniMax-M3.1-Flash",
        "DeepSeek-Flash",
        "DeepSeek-Flash",
        "MiniMax-M3.1-Flash",
    ]
    assert not calls[1][1]["已有观点"]
    assert calls[2][1]["已有观点"] == WORDS[:2]
    snap = view(db)
    assert snap["topics_left"] == 4 and snap["calls_left"] == 16
    t = snap["topics"][0]
    assert len(t["source"]["refs"]) == 1 and t["source"]["review"] == "conflict"
    assert len(t["posts"]) == 4 and t["posts"][-1]["revises"] == 1 and not t["running"]
    assert t["history"][-2]["input"] == 222 and t["history"][-2]["prompt_hash"]
    assert t["shared"] and t["history"][-1]["kind"] == "published"
    for reader in (OTHER, SimpleNamespace(id=35, role="user")):
        shared = view(db, reader)
        assert not shared["topics"][0]["history"] and not shared["choices"]
        assert shared["topics"][0]["posts"] == t["posts"]
        assert "source_hash" not in json.dumps(shared)
        assert forum.board(db, reader, page=2, focus=key)["topics"][0]["id"] == key
        assert not forum.board(db, reader, page=2)["topics"]
        with pytest.raises(HTTPException) as denied:
            forum.command(db, reader, key, "resume", t["version"])
        assert denied.value.status_code == 403
    assert forum.highlights(db) == [
        {"id": key, "title": "消费者会回访吗？", "label": "文化", "next": "是否有现场调查？"}
    ]
    assert len(calls) == 4


def test_permissions_and_budget(setup_forum, monkeypatch):
    db, calls = setup_forum
    key = list(forum.candidates_for(OWNER, db))[0]
    with pytest.raises(HTTPException) as e:
        forum.command(db, OTHER, key, "open", 0)
    assert e.value.status_code == 403
    with pytest.raises(HTTPException):
        forum.command(db, OWNER, "a" * 32, "open", 0)
    monkeypatch.setenv("ALLOY_PERSONAL_TEXT_BACKEND", "ark")
    with pytest.raises(HTTPException):
        forum.command(db, OWNER, key, "open", 0)
    monkeypatch.setenv("ALLOY_PERSONAL_TEXT_BACKEND", "minimax")
    monkeypatch.setattr(forum, "MAX_CALLS", 1)
    key, seq = start(db)
    with pytest.raises(HTTPException):
        forum.command(db, OWNER, view(db)["choices"][0]["id"], "open", 0)
    forum.run(key, seq)
    t = view(db)["topics"][0]
    assert t["history"][-1]["kind"] == "budget" and len(calls) == 1
    with pytest.raises(HTTPException):
        forum.command(db, OWNER, key, "share", t["version"])
    with pytest.raises(HTTPException) as exc:
        forum.command(db, OWNER, key, "resume", t["version"])
    assert exc.value.status_code == 429


@pytest.mark.parametrize(
    "output", ["", "{}", '{"source":1,"quote":"并不存在"}', '{"pass":true}', "null"]
)
def test_bad_or_empty_is_never_a_post(setup_forum, monkeypatch, output):
    db, _ = setup_forum
    monkeypatch.setattr(protocol.MiniMaxProvider, "complete", lambda *a, **k: output)
    key, seq = start(db)
    forum.run(key, seq)
    t = view(db)["topics"][0]
    assert not t["posts"] and not t["running"]
    assert not forum.highlights(db) and not forum.board(db, OTHER, focus=key)["topics"]
    assert view(db)["calls_left"] == 19
    assert t["history"][-1]["kind"] == ("abstained" if "pass" in output else "rejected")


def test_durable_resume_and_expiry(setup_forum, monkeypatch):
    db, calls = setup_forum
    key, seq = start(db)
    base = protocol.speak

    def busy(*args):
        raise trial.SlotDeferred(busy=True)

    monkeypatch.setattr(protocol, "speak", busy)
    forum.run(key, seq)
    t = view(db)["topics"][0]
    assert t["history"][-1]["kind"] == "busy"
    stale = forum.command(db, OWNER, key, "resume", t["version"])
    with pytest.raises(HTTPException):
        forum.command(db, OWNER, key, "interrupt", stale)
    monkeypatch.setattr(forum, "now", lambda: datetime.now(UTC) + timedelta(minutes=10))
    assert view(db)["topics"][0]["expired"]
    forum.command(db, OWNER, key, "interrupt", stale)
    monkeypatch.setattr(protocol, "speak", base)
    forum.run(key, stale)
    assert not calls
    version = view(db)["topics"][0]["version"]
    seq = forum.command(db, OWNER, key, "resume", version)
    forum.run(key, seq)
    assert len(view(db)["topics"][0]["posts"]) == 4


def test_deny_after_owner_deactivated(setup_forum):
    db, calls = setup_forum
    key, seq = start(db)
    db.get(User, OWNER.id).is_active = False
    db.commit()
    forum.run(key, seq)
    assert not calls
    assert view(db)["topics"][0]["history"][-1]["kind"] == "unavailable"


def test_personal_subscription_transport(setup_forum, monkeypatch):
    from app.services.llm import minimax_provider as provider

    db, _ = setup_forum

    def completion(*, model, messages, **kwargs):
        assert len(messages) == 2
        assert model == "MiniMax-M3.1-Flash"
        return SimpleNamespace(
            model=model,
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=60),
            choices=[
                SimpleNamespace(
                    finish_reason="stop",
                    message=SimpleNamespace(
                        content=json.dumps(
                            {
                                "source": 1,
                                "quote": "演唱会与老酒楼",
                                "body": WORDS[0],
                                "next": "有哪些反例？",
                            }
                        )
                    ),
                )
            ],
        )

    monkeypatch.setattr(protocol.MiniMaxProvider, "complete", ORIGINAL_COMPLETE)
    monkeypatch.setattr(
        provider,
        "OpenAI",
        lambda **kw: SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=completion))
        ),
    )
    key, seq = start(db)
    assert forum._turn(key, seq)
    t = view(db)["topics"][0]
    assert t["history"][-1]["http"] == 200
    assert t["history"][-1]["output"] == 60
    assert t["posts"][0]["model"] == "MiniMax-M3.1-Flash"


ORIGINAL_COMPLETE = protocol.MiniMaxProvider.complete


def test_rollover_and_member_preview(setup_forum, monkeypatch):
    db, calls = setup_forum
    when = datetime(2026, 12, 27, 15, 59, tzinfo=UTC)
    monkeypatch.setattr(forum, "now", lambda: when)
    options = forum.candidates_for(OWNER, db)
    source = next(iter(options.values()))
    options = {str(i) * 32: {**source, "question": str(i)} for i in range(6)}
    monkeypatch.setattr(forum, "candidates_for", lambda *_: options)
    for key in list(options)[:5]:
        when += timedelta(seconds=1)
        forum.run(key, forum.command(db, OWNER, key, "open", 0))
    assert len(calls) == 20
    assert [x["title"] for x in forum.highlights(db)] == ["4", "3", "2"]
    with pytest.raises(HTTPException) as caught:
        forum.command(db, OWNER, "5" * 32, "open", 0)
    assert caught.value.status_code == 429
    when += timedelta(minutes=1)
    assert view(db)["calls_left"] == 20 and view(db)["topics_left"] == 5


def test_legacy_visibility_only_migrates_reviewed_posts(setup_forum, monkeypatch):
    from importlib.util import module_from_spec, spec_from_file_location
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "alembic/versions/bb83fb273ac9_forum_members.py"
    spec = spec_from_file_location("publish_pilot", path)
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    db, _ = setup_forum
    for key in list(forum.candidates_for(OWNER, db))[:2]:
        forum.run(key, forum.command(db, OWNER, key, "open", 0))
        t = db.get(forum.Topic, key)
        db.delete(forum.ledger(db, t)[-1])
        t.version = 13
        t.shared = False
        db.commit()
    assert not forum.highlights(db)
    monkeypatch.setattr(
        migration,
        "REVIEWED",
        protocol.fingerprint([key, t.source, forum.posts(forum.ledger(db, t))]),
    )
    for flag in (True, True, False, False, True):
        migration.apply_visibility(db.connection(), flag)
        db.expire_all()
        assert len(view(db, OTHER)["topics"]) == int(flag)
        assert len(forum.highlights(db)) == int(flag)
    assert db.get(forum.Topic, key).version == 16


def test_autonomous_round_requires_consent_and_replies_once_per_slot(setup_forum, monkeypatch):
    db, calls = setup_forum
    when = datetime(2025, 1, 6, 0, 43, tzinfo=UTC)
    monkeypatch.setattr(forum, "now", lambda: when)
    monkeypatch.setattr(trial, "state", lambda: {})
    automation.tick()
    assert not view(db)["automatic"] and not calls
    assert "automatic" not in view(db, OTHER)
    with pytest.raises(HTTPException):
        automation.configure(db, OTHER, True)
    automation.configure(db, OWNER, True)
    automation.tick()
    automation.tick()
    assert len(calls) == 4
    topic = view(db, OTHER)["topics"][0]
    assert topic["source"]["category"] == "专题" and not topic["history"]
    when += timedelta(hours=1)

    def reply(self, prompt, **kw):
        calls.append(json.loads(prompt))
        self.forum_usage = {"model": self.model}
        return json.dumps(
            {
                "body": "应比较同商圈未举办演出的餐厅是否也出现同期客流改善。",
                "source": 1,
                "quote": "演唱会与老酒楼",
                "next": "商圈对照组如何选择？",
                "reply_to": 2,
            }
        )

    monkeypatch.setattr(protocol.MiniMaxProvider, "complete", reply)
    monkeypatch.setattr(trial, "state", lambda: {"state": "cooldown"})
    automation.tick()
    assert len(calls) == 4
    monkeypatch.setattr(trial, "state", lambda: {})
    automation.tick()
    automation.tick()
    assert len(calls) == 5 and len(calls[-1]["已有观点"]) == 4
    assert view(db, OTHER)["topics"][0]["posts"][-1]["reply_to"] == 2
    assert view(db)["calls_left"] == 15
    assert [e.kind for e in forum.ledger(db, db.get(forum.Topic, topic["id"]))].count(
        "published"
    ) == 1
    when += timedelta(hours=1)
    automation.configure(db, OWNER, False)
    automation.tick()
    assert len(calls) == 5
    automation.configure(db, OWNER, True)
    automation.tick()  # duplicate body rejected
    when += timedelta(hours=1)
    automation.tick()  # no retry
    assert len(calls) == 6 and len(view(db, OTHER)["topics"][0]["posts"]) == 5
    assert view(db)["topics"][0]["history"][-1]["kind"] == "rejected"


def test_reply_guard_and_visibility(setup_forum, monkeypatch):
    db, calls = setup_forum
    key, seq = start(db)
    forum.run(key, seq)
    topic = view(db)["topics"][0]
    for user, version in [(OTHER, topic["version"]), (OWNER, 0)]:
        with pytest.raises(HTTPException):
            forum.command(db, user, key, "reply", version)
    seq = forum.command(db, OWNER, key, "reply", topic["version"])
    assert len(view(db, OTHER)["topics"][0]["posts"]) == 4
    assert forum.highlights(db)
    forum.run(key, seq)
    assert len(calls) == 5
    assert view(db)["topics"][0]["history"][-1]["kind"] == "rejected"
    assert len(view(db, OTHER)["topics"][0]["posts"]) == 4
    raw = {
        "body": "应比较同商圈未举办演出的餐厅是否也出现同期客流改善。",
        "source": 1,
        "quote": "演唱会与老酒楼",
        "next": "商圈对照组如何选择？",
    }
    for target in (True, "3", 0, 5, None):
        with pytest.raises(ValueError):
            protocol.checked(
                json.dumps(dict(raw, reply_to=target)), topic["source"], topic["posts"]
            )
