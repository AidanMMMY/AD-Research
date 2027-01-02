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

    redis = SimpleNamespace(
        get=state.get,
        exists=lambda *keys: any(k in state for k in keys),
        set=set_value,
        pttl=lambda key: 900000 if key in state else -2,
    )
    monkeypatch.setenv("FORUM_GLM_FREE", "0")
    monkeypatch.setattr(trial, "state", lambda: {})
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
    assert snap["topics_left"] == forum.MAX_TOPICS - 1 and snap["calls_left"] == forum.MAX_CALLS - 4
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
        {
            "id": key,
            "title": "消费者会回访吗？",
            "label": "文化",
            "next": "是否有现场调查？",
            "role": t["posts"][-1]["role"],
            "agent_id": "culture",
            "at": t["posts"][-1]["at"],
        }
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
    assert view(db)["calls_left"] == forum.MAX_CALLS - 1
    assert t["history"][-1]["kind"] == ("abstained" if "pass" in output else "rejected")
    if "pass" not in output:
        expected = {"": "json", "null": "object", "{}": "source"}.get(output, "quote")
        assert t["history"][-1]["validation"] == expected
        assert "并不存在" not in json.dumps(t["history"], ensure_ascii=False)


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
    monkeypatch.setattr(forum, "MAX_TOPICS", 5)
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
    assert view(db)["calls_left"] == forum.MAX_CALLS and view(db)["topics_left"] == forum.MAX_TOPICS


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
    assert view(db)["calls_left"] == forum.MAX_CALLS - 5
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


def test_freely_respond_beyond_eight_without_filler(setup_forum, monkeypatch):
    db, _ = setup_forum
    key, seq = start(db)
    forum.run(key, seq)
    sentences = iter(
        [
            "我不信。",
            "演出散场时，厨房还接单吗？",
            "等一下，这和客人愿不愿意再来是两回事。",
            "酒楼会不会干脆按场地收费？",
            "我收回前面那句。\n" + "得先问清楚客人到底花的钱都去了哪儿。" * 18,
        ]
    )

    def reply(self, prompt, **kw):
        self.forum_usage = {"model": self.model}
        return json.dumps({"body": next(sentences), "source": 1, "quote": TITLE, "reply_to": 1})

    monkeypatch.setattr(protocol.MiniMaxProvider, "complete", reply)
    for _ in range(5):
        t = view(db)["topics"][0]
        forum.run(key, forum.command(db, OWNER, key, "reply", t["version"]))
    posts = view(db, OTHER)["topics"][0]["posts"]
    assert len(posts) == 9 and len(posts[-1]["body"]) > 240 and not posts[-1]["next"]
    assert forum.highlights(db)[0]["comment"]


@pytest.mark.parametrize(("start_hour", "used"), [(4, 9), (15, 1)])
def test_choose_other_topic_without_extra_attempt(setup_forum, monkeypatch, start_hour, used):
    db, calls = setup_forum
    when = datetime(2025, 1, 6, start_hour, 40, tzinfo=UTC)
    monkeypatch.setattr(forum, "now", lambda: when)
    key, seq = start(db)
    forum.run(key, seq)
    src = view(db)["topics"][0]["source"]
    monkeypatch.setattr(
        forum, "candidates_for", lambda *_: {"b" * 32: dict(src, question="餐厅接得住吗？")}
    )
    k, seq = start(db)
    forum.run(k, seq)
    assert len(calls) == 8
    when += automation.REPLY_GAP + timedelta(seconds=1)
    automation.configure(db, OWNER, True)
    monkeypatch.setattr(trial, "state", lambda: {})

    def reply(self, prompt, **kw):
        assert json.loads(prompt)["其他帖子"][0]["选题"] == "消费者会回访吗？"
        self.forum_usage = {"model": self.model}
        return json.dumps(
            {
                "thread": 2,
                "body": "我不同意，酒楼也可能只是把场地租出去。",
                "source": 1,
                "quote": TITLE,
                "reply_to": 3,
            }
        )

    monkeypatch.setattr(protocol.MiniMaxProvider, "complete", reply)
    forum.run(
        k, forum.command(db, OWNER, k, "reply", view(db)["topics"][0]["version"], via="scheduler")
    )
    result = view(db)
    assert result["calls_left"] == forum.MAX_CALLS - used
    counts = {t["id"]: len(t["posts"]) for t in view(db, OTHER)["topics"]}
    assert counts == {key: 5, k: 4}


def test_evidence_requires_exact_quote(setup_forum):
    db, _ = setup_forum
    source = view(db)["choices"][0]
    raw = {
        "source": 1,
        "body": "我不同意。",
        "quote": TITLE,
        "lookup": "老酒楼",
        "web_source": 1,
        "web_quote": "现场调查",
    }
    with pytest.raises(ValueError):
        protocol.checked(json.dumps(raw), source, [])
    news = [{"title": "老酒楼现场调查"}]
    assert protocol.checked(json.dumps(raw), source, [], news=news)["web"]["quote"] == "现场调查"
    raw["body"] = "客人增加了50%"
    with pytest.raises(ValueError):
        protocol.checked(json.dumps(raw), source, [], news=news)


def test_glm_public_only_fixed_free_endpoint(setup_forum, monkeypatch):
    db, calls = setup_forum
    tools = protocol.public_tools
    monkeypatch.setenv("FORUM_GLM_FREE", "1")
    monkeypatch.setenv("GLM_BASE_URL", tools.BASE)
    monkeypatch.setenv("GLM_API_KEY", "unused")
    monkeypatch.setattr(tools, "get_redis_client", automation.get_redis_client)

    def reply(url, **kw):
        assert url == tools.BASE + "/chat/completions" and kw["json"]["model"] == "glm-4.7-flash"
        content = json.dumps(
            {"body": "我倒觉得，吃饭的人未必买了演出票。", "quote": TITLE, "source": 1}
        )
        return SimpleNamespace(
            status_code=200,
            headers={},
            json=lambda: {
                "model": tools.MODEL,
                "choices": [{"finish_reason": "stop", "message": {"content": content}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 70},
            },
        )

    monkeypatch.setattr(tools.httpx, "post", reply)
    forum.run(*start(db))
    assert len(calls) == 3
    assert view(db, OTHER)["topics"][0]["posts"][1]["model"] == tools.MODEL


def test_search_only_accepts_public_dated_headlines(monkeypatch):
    from contextlib import contextmanager

    tools = protocol.public_tools
    monkeypatch.setenv("FORUM_NEWS_SEARCH", "1")
    calls = []

    @contextmanager
    def read(method, url, **kw):
        assert not kw["follow_redirects"] and not kw["trust_env"]
        calls.append(url)
        rss = b"<rss><channel><item><title>Concert scene</title><source>Press</source><pubDate>Mon, 06 Jan 2025 08:00:00 GMT</pubDate><link>https://news.google.com/rss/articles/abc</link></item></channel></rss>"
        yield SimpleNamespace(status_code=200, iter_bytes=lambda _: [rss])

    monkeypatch.setattr(tools.httpx, "stream", read)
    when = datetime(2025, 1, 6, 10, tzinfo=UTC)
    assert not tools.headlines("https://invalid.example", when)
    assert tools.headlines("Concert", when)[0]["publisher"] == "Press"
    assert not tools.headlines("Concert", when - timedelta(days=1))
    assert not tools.headlines("Other", when)
    assert set(calls) == {"https://news.google.com/rss/search"}


@pytest.fixture
def throttled_glm(setup_forum, monkeypatch):
    db, calls = setup_forum
    tools = protocol.public_tools
    monkeypatch.setenv("FORUM_GLM_FREE", "1")
    monkeypatch.setenv("GLM_BASE_URL", tools.BASE)
    monkeypatch.setenv("GLM_API_KEY", "unused")
    monkeypatch.setattr(tools, "get_redis_client", automation.get_redis_client)
    sent = []

    def throttle(*args, **kwargs):
        sent.append(1)
        return SimpleNamespace(
            status_code=429,
            headers={"Retry-After": "950.25"},
            json=lambda: {"error": {"code": "1305", "message": "private"}},
        )

    monkeypatch.setattr(tools.httpx, "post", throttle)
    return db, calls, sent


def test_glm_429_prevents_empty_attempt_and_hidden_fallback(throttled_glm, monkeypatch):
    db, calls, sent = throttled_glm
    forum.run(*start(db))
    board = view(db)
    topic = board["topics"][0]
    event = topic["history"][-1]
    assert event["http"] == 429 and event["provider_code"] == "1305"
    assert event["cooldown"] == 951 and "private" not in json.dumps(event)
    assert board["glm_gate"] == {"state": "cooldown", "retry_after": 900}
    assert "glm_gate" not in view(db, OTHER) and not view(db, OTHER)["topics"]
    with pytest.raises(HTTPException) as error:
        forum.command(db, OWNER, topic["id"], "resume", topic["version"])
    assert error.value.status_code == 429 and error.value.headers["Retry-After"] == "900"
    monkeypatch.delenv("GLM_API_KEY")
    with pytest.raises(HTTPException) as error:
        forum.command(db, OWNER, topic["id"], "resume", topic["version"])
    assert error.value.status_code == 503
    assert view(db)["calls_left"] == forum.MAX_CALLS - 2 and len(sent) == len(calls) == 1


@pytest.mark.parametrize("intervention", [False, True])
def test_scheduled_continuation_only_once_and_never_after_manual_resume(
    throttled_glm, monkeypatch, intervention
):
    db, calls, sent = throttled_glm
    when = datetime(2025, 1, 6, 0, 43, tzinfo=UTC)
    monkeypatch.setattr(forum, "now", lambda: when)
    automation.configure(db, OWNER, True)
    automation.tick()
    assert len(sent) == len(calls) == 1
    when += timedelta(hours=1)
    automation.tick()  # Redis still says to wait
    assert len(sent) == 1
    redis = automation.get_redis_client()
    redis.pttl = lambda _: -2
    if intervention:
        t = view(db)["topics"][0]
        forum.run(t["id"], forum.command(db, OWNER, t["id"], "resume", t["version"]))
    when += timedelta(hours=1)
    automation.tick()
    automation.tick()
    when += timedelta(hours=1)
    automation.tick()
    assert len(calls) == 1 and len(sent) == 2 and view(db)["calls_left"] == forum.MAX_CALLS - 3
    trail = view(db)["topics"][0]["history"]
    assert [e["via"] for e in trail if e["kind"] == "resumed"] == [
        "web" if intervention else "scheduler"
    ]
    assert not view(db, OTHER)["topics"]


def test_cooldown_between_command_and_turn_preserves_attempt(setup_forum, monkeypatch):
    db, calls = setup_forum
    key, seq = start(db)
    monkeypatch.setattr(trial, "state", lambda: {"state": "quota", "retry_after": 51})
    forum.run(key, seq)
    board = view(db)
    assert not calls and board["calls_left"] == forum.MAX_CALLS
    assert board["topics"][0]["history"][-1]["kind"] == "cooldown"
    assert not board["topics"][0]["running"]


def test_numbers_are_prompt_hints_not_alternate_evidence():
    title = "演唱会与老酒楼的周末，客流升 3.5%"
    src = {"label": "观察", "category": "专题", "question": "变化？", "refs": [{"title": title}]}
    _, prompt = protocol.messages(src, [])
    assert json.loads(prompt)["原题"][0]["题内数字"] == ["3.5%"]
    raw = {"body": "客流升 3.5%", "quote": TITLE, "source": 1}
    with pytest.raises(protocol.InvalidPost, match="number"):
        protocol.checked(json.dumps(raw), src, [])


def test_bulletin_only_lists_real_posts_across_all_pages(setup_forum):
    from app.services.agent_forum import bulletin

    db, calls = setup_forum
    key, seq = start(db)
    assert bulletin.index(db, OWNER)["items"] == []
    with pytest.raises(HTTPException):
        bulletin.thread(db, OWNER, key)
    forum.run(key, seq)
    db.expire_all()
    view = bulletin.thread(db, OTHER, key)
    assert not view["owner"] and "history" not in view and len(view["posts"]) == 4
    assert bulletin.thread(db, OWNER, key)["owner"]
    original = bulletin.index(db, OTHER)["items"][0]
    t = db.get(forum.Topic, key)
    ts = datetime(2024, 1, 1, tzinfo=UTC)
    for n in range(18):
        clone = forum.Topic(
            id=f"{n:032x}",
            source={**t.source, "label": "专题组", "question": f"Topic%_{n}"},
            version=5,
            shared=True,
            owner=OWNER.id,
            updated=forum.now(),
        )
        db.add(clone)
        db.flush()
        for i in range(3 if n == 17 else 4):
            db.add(
                forum.Entry(
                    topic=clone.id,
                    seq=i + 1,
                    kind="posted",
                    data={"role": str(i)},
                    at=ts + timedelta(days=n, minutes=i),
                )
            )
        db.add(
            forum.Entry(
                topic=clone.id,
                seq=5,
                kind="rejected",
                data={"role": "private"},
                at=forum.now() + timedelta(days=2),
            )
        )
    db.commit()
    catalog = bulletin.index(db, OTHER)
    assert catalog["total"] == 18 and len(catalog["items"]) == 16
    assert catalog["items"][0] == original
    assert catalog["items"][1]["last_author"] == "3"
    assert catalog["items"][1]["author"] == "0" and catalog["items"][1]["replies"] == 3
    assert len(bulletin.index(db, OTHER, page=2)["items"]) == 2
    assert bulletin.index(db, OTHER, section="专题组")["total"] == 17
    assert bulletin.index(db, OTHER, query="topic%_0")["total"] == 1
    assert bulletin.index(db, OTHER, query="Topic__0")["total"] == 0
    assert "private" not in json.dumps(catalog)
    with pytest.raises(HTTPException):
        bulletin.thread(db, OTHER, f"{17:032x}")
    db.add(
        forum.Entry(
            topic=f"{0:032x}",
            seq=6,
            kind="posted",
            data={"role": "new"},
            at=forum.now() + timedelta(days=1),
        )
    )
    db.get(forum.Topic, f"{0:032x}").version = 6
    db.commit()
    assert bulletin.index(db, OTHER)["items"][0]["last_author"] == "new"
    assert bulletin.index(db, OTHER, sort="created")["items"][0] == original
    assert len(calls) == 4


def test_forum_member_http_scope(setup_forum):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool

    from app.api.v1 import agent_forum as routes

    db, calls = setup_forum
    key, seq = start(db)
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    for table in (forum.Topic.__table__, forum.Entry.__table__):
        table.create(engine)
    reader_db = sessionmaker(bind=engine)()
    api = FastAPI()
    api.include_router(routes.router, prefix="/forum")
    api.dependency_overrides[routes.get_db] = lambda: reader_db
    with TestClient(api) as http:
        assert http.get("/forum/topics").status_code in (401, 403)
        assert http.get(f"/forum/topics/{key}").status_code in (401, 403)
        api.dependency_overrides[routes.get_current_user] = lambda: OTHER
        assert http.get(f"/forum/topics/{key}").status_code == 404
        assert http.get("/forum/topics?page=0").status_code == 422
        assert http.get("/forum/topics?sort=random").status_code == 422
        assert not calls
        forum.run(key, seq)
        db.expire_all()
        reader_db.merge(db.get(forum.Topic, key))
        for entry in db.query(forum.Entry):
            reader_db.merge(entry)
        reader_db.commit()
        result = http.get("/forum/topics")
        assert result.headers["cache-control"] == "private, no-store"
        assert result.json()["total"] == 1 and not result.json()["owner"]
        assert http.get(f"/forum/topics/{key}").json()["posts"][0]["body"] == WORDS[0]
        assert (
            http.post("/forum", json={"id": key, "action": "reply", "version": 1}).status_code
            == 403
        )
        assert len(calls) == 4
    reader_db.close()
    engine.dispose()


def test_native_members_are_pinned_to_posts_not_providers(setup_forum):
    from app.services.agent_forum import bulletin, members

    db, calls = setup_forum
    key, seq = start(db)
    forum.run(key, seq)
    thread = bulletin.thread(db, OTHER, key)
    posts = thread["posts"]
    assert [p["agent_id"] for p in posts] == ["culture", "skeptic", "industry", "culture"]
    assert all(p["executor"] == "native" and p["edition"] == members.EDITION for p in posts)
    assert posts[1]["model"] == posts[2]["model"] and not calls[1][1]["已有观点"]
    catalog = bulletin.index(db, OTHER, member="industry")
    assert catalog["items"][0]["author_id"] == "culture"
    assert sum(m["posts"] for m in catalog["members"]) == 4
    assert next(m for m in catalog["members"] if m["id"] == "culture")["posts"] == 2
    assert bulletin.index(db, OTHER, member="macro")["total"] == 0
    with pytest.raises(HTTPException):
        bulletin.index(db, OTHER, member="unregistered")
    db.get(forum.Topic, key).shared = False
    db.flush()
    hidden = bulletin.index(db, OTHER, member="culture")
    assert hidden["total"] == 0 and not any(m["posts"] for m in hidden["members"])
    assert len(calls) == 4


def test_member_lenses_and_legacy_host():
    from app.services.agent_forum import members

    seen = set()
    assert len(members.MEMBERS) == 24
    for label in [
        "漫游",
        *(label for member in members.MEMBERS.values() for label in member.desks),
    ]:
        source = {"category": "自由分享" if label == "漫游" else "专题", "label": label}
        history = []
        for i, slot in enumerate(protocol.ROLES):
            identity, seat = members.assign(source, history, slot, [])
            assert seat[1] == slot[1] and members.MEMBERS[identity["agent_id"]].method in seat[2]
            history.append(identity)
            seen.add(identity["agent_id"])
        assert history[0] == history[3] and len({h["agent_id"] for h in history}) == 3
        assert not members.assign(source, [{}] * 3, protocol.ROLES[3], [])[0]
        guest, _ = members.assign(source, history, protocol.GUESTS[0], [])
        assert guest["agent_id"] not in {h["agent_id"] for h in history}
    assert seen == set(members.MEMBERS)


def test_public_pilot_and_scheduled_throttle_rejoin_only_a_future_slot(setup_forum, monkeypatch):
    db, calls = setup_forum
    when = datetime(2025, 1, 6, 0, 43, tzinfo=UTC)
    monkeypatch.setattr(forum, "now", lambda: when)
    key, seq = start(db)
    forum.run(key, seq)
    t = db.get(forum.Topic, key)
    forum.append(db, t, "share", {"via": "bb83fb273ac9"})
    db.commit()
    assert [row.id for row, _ in automation.eligible(db, OWNER)] == [key]
    forum.append(db, t, "reply", {"via": "scheduler"})
    forum.append(db, t, "attempt", {})
    receipt = {
        "attempt": t.version,
        "plan": "GLM free API",
        "http": 429,
        "provider_code": "1305",
        "cooldown": 14400,
    }
    forum.append(db, t, "unavailable", receipt)
    db.commit()
    monkeypatch.setattr(protocol.public_tools, "glm_enabled", lambda: True)
    monkeypatch.setattr(protocol.public_tools, "glm_gate", lambda: {})
    when += timedelta(hours=3)
    assert not list(automation.eligible(db, OWNER))
    when += timedelta(hours=1)
    monkeypatch.setattr(protocol.public_tools, "glm_gate", lambda: {"state": "cooldown"})
    assert not list(automation.eligible(db, OWNER))
    monkeypatch.setattr(protocol.public_tools, "glm_gate", lambda: {})
    assert automation.choose(db, OWNER, when.astimezone(automation.SHANGHAI), 5, 1) == (
        key,
        "reply",
        t.version,
    )
    assert len(calls) == 4
    t.shared = False
    db.commit()
    assert not list(automation.eligible(db, OWNER))


def test_unknown_manual_and_unreviewed_history_stay_out_of_rotation():
    def entry(kind, seq, **data):
        return SimpleNamespace(kind=kind, seq=seq, at=forum.now() - timedelta(days=2), data=data)

    automatic = [entry("reply", 1, via="scheduler"), entry("attempt", 2)]
    rejected = entry("rejected", 3, attempt=2, validation="source")
    assert automation._ready_for_new_reply([*automatic, rejected])
    assert not automation._ready_for_new_reply([entry("share", 1, via="web")])
    assert not automation._ready_for_new_reply([*automatic, entry("unknown", 3, attempt=2)])
    assert not automation._ready_for_new_reply([*automatic, entry("rejected", 3, attempt=7)])
    automatic[0].data["via"] = "web"
    assert not automation._ready_for_new_reply([*automatic, rejected])


def test_stringified_reference_requires_exact_assigned_headline():
    source = {"refs": [{"title": TITLE}, {"title": "完全不同的题目"}]}
    raw = {"body": "先看回访。", "source": "1", "quote": TITLE}
    assert protocol.checked(json.dumps(raw), source, [])["source"] == 1
    for ref in (None, False, 1.0, "01", "１", "2", 2, "0", "1.0", "1 ", "媒体"):
        with pytest.raises(protocol.InvalidPost):
            protocol.checked(json.dumps(dict(raw, source=ref)), source, [])


def test_quarter_hour_slots_preserve_priority_and_round_robin(setup_forum, monkeypatch):
    db, calls = setup_forum
    now = datetime(2025, 1, 5, 18, 13, tzinfo=UTC)
    monkeypatch.setattr(forum, "now", lambda: now)
    source = next(iter(forum.candidates_for(OWNER, db).values()))
    options = {
        f"{i:032x}": dict(
            source, question=f"题{i}", refs=[dict(source["refs"][0], id=i, title=TITLE + str(i))]
        )
        for i in range(1, 16)
    }
    monkeypatch.setattr(forum, "candidates_for", lambda *_: options)
    automation.configure(db, OWNER, True)
    cache = automation.get_redis_client()
    cache.set("lock:daily_digest", 1)
    automation.tick()
    assert not calls
    monkeypatch.setattr(cache, "exists", lambda *_: False)
    automation.tick()
    automation.tick()
    assert len(calls) == 4
    first = view(db, OTHER)["topics"][0]
    now += timedelta(minutes=15)
    automation.tick()
    assert len(calls) == 4  # no immediate repeat in this thread
    now += timedelta(minutes=15)
    automation.tick()
    automation.tick()
    assert len(calls) == 5
    now += timedelta(minutes=90)
    automation.tick()
    assert len(calls) == 9
    assert len(view(db, OTHER)["topics"]) == 2
    assert view(db)["calls_limit"] == 96 and view(db)["topics_limit"] == 12
    assert first["id"] != view(db, OTHER)["topics"][0]["id"]


def test_public_news_choices_have_frozen_headlines_only(setup_forum, monkeypatch):
    from app.services.news import reading

    db, _ = setup_forum
    news = {
        "id": 18,
        "source": "press",
        "title": "央行利率调整引发关注",
        "importance": 5,
        "published_at": "2025-01-05T18:14:00+00:00",
        "summary_zh": "不可转交的摘要",
    }
    monkeypatch.setattr(
        reading,
        "reading_desk",
        lambda *_: {
            "items": [
                dict(news, id=20, importance=2),
                dict(news, id=21, title="https://example.org"),
                news,
                dict(news, id=23),
            ]
        },
    )
    offers = [s for s in forum.candidates_for(OWNER, db).values() if s["category"] == "要闻"]
    assert len(offers) == 1 and offers[0]["refs"][0]["id"] == 18
    assert offers[0]["cutoff"] == "2025-01-06" and offers[0]["label"] == "利率与信贷"
    assert news["summary_zh"] not in str(offers)


def test_model_diversity_and_actual_seat_receipts(setup_forum, monkeypatch):
    db, calls = setup_forum
    tools = protocol.public_tools
    monkeypatch.setattr(tools, "glm_enabled", lambda: True)
    monkeypatch.setattr(tools, "glm_gate", lambda: {})

    def glm(system, prompt, meta):
        calls.append(("glm", json.loads(prompt)))
        meta.update(model=tools.MODEL, http=200, result="ok")
        return json.dumps({"body": WORDS[1], "source": 1, "quote": TITLE})

    monkeypatch.setattr(tools, "glm", glm)
    forum.run(*start(db))
    t = view(db, OTHER)["topics"][0]
    assert len(calls) == 4
    assert [p["model"] for p in t["posts"]] == [
        "MiniMax-M3.1-Flash",
        "glm-4.7-flash",
        "DeepSeek-Flash",
        "MiniMax-M3.1-Flash",
    ]
    assert not calls[1][1]["已有观点"]
    assert len({p["agent_id"] for p in t["posts"]}) == 3
    assert [forum.needs_glm(i, t["id"], 1) for i in range(4, 10)] == [False, True, False] * 2


def test_active_day_protects_late_launches_without_increasing_budget(setup_forum, monkeypatch):
    """Full acceptance is a stress case. No external tools or model calls."""
    from sqlalchemy import select

    from app.services.agent_forum import members

    db, _ = setup_forum
    clock = datetime(2025, 1, 6, 0, 13, tzinfo=automation.SHANGHAI)
    monkeypatch.setattr(forum, "now", lambda: clock.astimezone(UTC))
    first = next(iter(forum.candidates_for(OWNER, db).values()))
    options = {
        f"{n:032x}": dict(
            first,
            question=f"fixture-{n}",
            label=label,
            refs=[dict(first["refs"][0], id=n, title=f"fixture-{n}")],
        )
        for n, label in enumerate(
            [desk for profile in members.MEMBERS.values() for desk in profile.desks], 1
        )
    }
    monkeypatch.setattr(forum, "candidates_for", lambda *_: options)
    monkeypatch.setattr(protocol.public_tools, "glm_enabled", lambda: True)
    monkeypatch.setattr(protocol.public_tools, "glm_gate", lambda: {})

    def speak(owner, source, previous, meta, seat, choices):
        meta["model"] = "isolated"
        return "ok", {
            "body": "fixture",
            "quote": source["refs"][0]["title"],
            "source": 1,
            "next": "",
            "reply_to": None,
        }

    monkeypatch.setattr(protocol, "speak", speak)
    automation.configure(db, OWNER, True)
    for _ in range(96):
        assert clock.minute in automation.MINUTES
        automation.tick()
        first_result = forum.totals(db)
        automation.tick()
        assert forum.totals(db) == first_result
        clock += timedelta(minutes=15)
    events = db.scalars(select(forum.Entry)).all()
    attempts = [e for e in events if e.kind == "attempt"]
    assert sum(e.kind == "published" for e in events) == 12
    assert sum(e.kind == "reply" for e in events) == 48
    assert len(attempts) == len({e.slot for e in attempts}) == 96
    assert len({e.data["agent_id"] for e in attempts}) > 8
    assert forum.totals(db)[1:] == (0, 0)


def test_second_scheduled_panel_is_independent_of_first_glm_failure(throttled_glm, monkeypatch):
    db, calls, sent = throttled_glm
    clock = datetime(2025, 1, 6, 0, 43, tzinfo=UTC)
    monkeypatch.setattr(forum, "now", lambda: clock)
    automation.configure(db, OWNER, True)
    automation.tick()
    first = view(db)["topics"][0]
    assert first["next_needs_glm"] and len(first["posts"]) == 1 and len(sent) == 1
    source = first["source"]
    key = "e" * 32
    other = dict(source, refs=[dict(source["refs"][0], id=501, title=TITLE + "新进展")])
    monkeypatch.setattr(forum, "candidates_for", lambda *_: {key: other})
    clock += timedelta(hours=2)
    assert automation.choose(db, OWNER, clock.astimezone(automation.SHANGHAI), 2, 1) == (
        key,
        "open",
        0,
    )
    seq = forum.command(db, OWNER, key, "open", 0, via="scheduler")
    pending = next(t for t in view(db)["topics"] if t["id"] == key)
    assert pending["history"][0]["panel"] == "dual" and not pending["next_needs_glm"]
    forum.run(key, seq)
    visible = view(db, OTHER)["topics"]
    assert [t["id"] for t in visible] == [key]
    assert [p["model"] for p in visible[0]["posts"]] == [
        "MiniMax-M3.1-Flash",
        "DeepSeek-Flash",
        "DeepSeek-Flash",
        "MiniMax-M3.1-Flash",
    ]
    assert len(calls) == 5 and len(sent) == 1
    assert not calls[2][1]["已有观点"]
    with pytest.raises(HTTPException) as exc:
        forum.command(db, OWNER, first["id"], "resume", first["version"])
    assert exc.value.status_code == 429
    assert not forum.scheduled_dual(2)


@pytest.mark.parametrize("reason", ["json", "number", "source", "body", "duplicate_key"])
def test_scheduled_format_repair_is_bounded(setup_forum, monkeypatch, reason):
    db, calls = setup_forum
    when = datetime(2025, 1, 6, 0, 43, tzinfo=UTC)
    monkeypatch.setattr(forum, "now", lambda: when)
    automation.configure(db, OWNER, True)
    original = protocol.MiniMaxProvider.complete
    systems = []

    def answer(self, prompt, **kw):
        raw = original(self, prompt, **kw)
        self.forum_usage["finish"] = "stop"
        systems.append(kw["system"])
        if len(calls) != 3:
            return json.dumps(
                {**json.loads(raw), "body": WORDS[len(calls) - 1 - int(len(calls) > 3)]}
            )
        return {
            "json": "incomplete",
            "number": json.dumps(dict(json.loads(raw), body="多了789人")),
            "source": json.dumps(dict(json.loads(raw), source=42)),
            "body": json.dumps(dict(json.loads(raw), body="建议买入")),
            "duplicate_key": '{"pass":true,"pass":false}',
        }[reason]

    monkeypatch.setattr(protocol.MiniMaxProvider, "complete", answer)
    automation.tick()
    assert len(calls) == 3 and not view(db, OTHER)["topics"]
    when += timedelta(minutes=15)
    automation.tick()
    assert len(calls) == 3
    when += timedelta(minutes=15)
    automation.tick()
    if reason in {"body", "duplicate_key"}:
        assert len(calls) == 3 and not view(db, OTHER)["topics"]
    else:
        assert len(calls) == 5 and protocol.CORRECTIONS[reason] in systems[3]
        assert len(view(db, OTHER)["topics"][0]["posts"]) == 4
        assert view(db)["calls_left"] == forum.MAX_CALLS - 5


def test_forum_audit_distinguishes_publication_from_opening(setup_forum, monkeypatch):
    from scripts.audit_forum_delivery import audit

    db, _ = setup_forum
    when = datetime(2025, 1, 6, 15, 59, tzinfo=UTC)
    monkeypatch.setattr(forum, "now", lambda: when)
    key, seq = start(db)
    when += timedelta(minutes=1)
    forum.run(key, seq)
    db.expire_all()
    prior = audit(db, date(2025, 1, 6))
    today = audit(db, date(2025, 1, 7))
    assert prior["opened"] == 1 and prior["completed_currently_visible"] == 0
    assert today["opened"] == 0 and today["completed_currently_visible"] == 1
    assert today["completed_different_opening_models"] == 1
    assert today["completed_different_opening_headlines"] == 0
    assert today["visible_floors_with_traceable_quote"] == 4
    assert today["visible_floors_written"] == 4 and today["followups_after_panel"] == 0
    assert key not in json.dumps(today)
    topic = db.get(forum.Topic, key)
    topic.shared = False
    db.commit()
    hidden = audit(db, date(2025, 1, 7))
    assert hidden["visible_floors_written"] == 0
    assert hidden["accepted_including_drafts"] == 4


def test_opening_guide_is_optional_and_stays_with_the_host():
    src = {"label": "漫游", "category": "自由分享", "question": TITLE, "refs": [{"title": TITLE}]}
    seat = ("文化观察员", "forum_author", "看看散场后谁还留在街上。")
    system, _ = protocol.messages(src, [], seat)
    assert seat[2] in system and protocol.OPENING_GUIDE in system
    assert "只看到了题录" in system and r"\n\n" in system
    assert protocol.checked('{"pass":true}', src, []) is None
    brief = {"body": "只看了题录，散场后酒楼还营业吗？", "quote": TITLE, "source": 1}
    assert protocol.checked(json.dumps(brief), src, [])["body"] == brief["body"]
    for count in (1, 2, 3, 4):
        system, _ = protocol.messages(src, [{"body": "甲", "role": "乙"}] * count)
        assert protocol.OPENING_GUIDE not in system
    with pytest.raises(protocol.InvalidPost, match="length"):
        protocol.checked(json.dumps(dict(brief, body="文" * 1801)), src, [])


@pytest.mark.parametrize("count", [4, 11])
def test_long_opening_survives_followup_and_other_topic_context(count):
    src = {"label": "漫游", "category": "自由分享", "question": TITLE, "refs": [{"title": TITLE}]}
    counterexample = "如果没有演出的周末，回头客也愿意专程来吃饭，我就会改口。"
    body = "只看到题录。\n\n" + "散场后，谁还留在街上？" * 65 + "\n\n" + counterexample
    assert 700 <= len(body) <= 850 and body.index(counterexample) > 460
    raw = json.dumps({"body": body, "source": 1, "quote": TITLE}, ensure_ascii=False)
    opener = dict(protocol.checked(raw, src, []), role="文化观察员")
    _, blind = protocol.messages(src, [opener])
    assert json.loads(blind)["已有观点"] == [] and counterexample not in blind
    history = [opener] + [{"role": "食客", "body": "聊" * 700} for _ in range(count - 1)]
    other = [dict(opener, body="原" * 1798 + "尾句"), *history[1:]]
    _, prompt = protocol.messages(src, history, options=[(src, other)])
    context = json.loads(prompt)
    floors = context["已有观点"]
    assert floors[0]["发言"] == body
    assert context["其他帖子"][0]["已有观点"][0]["发言"] == other[0]["body"]
    assert [post["楼"] for post in floors] == [1, *range(max(2, count - 4), count + 1)]
    assert all(len(post["发言"]) == 460 for post in floors[1:])


def test_sustained_glm_pressure_only_replans_new_openings(throttled_glm, monkeypatch):
    db, calls, sent = throttled_glm
    clock = datetime(2025, 1, 6, 0, 43, tzinfo=UTC)
    monkeypatch.setattr(forum, "now", lambda: clock)
    automation.configure(db, OWNER, True)
    automation.tick()
    assert not forum.glm_pressure(db)
    clock += timedelta(minutes=30)
    automation.get_redis_client().pttl = lambda _: -2
    automation.tick()
    assert len(sent) == 2 and forum.glm_pressure(db)
    first = view(db)["topics"][0]
    assert first["next_needs_glm"] and len(first["posts"]) == 1
    assert forum.scheduled_panel(db, 2) == "glm_429_1305"
    assert forum.scheduled_panel(db, 1) == "rotation"
    key = "f" * 32
    source = first["source"]
    other = dict(source, refs=[dict(source["refs"][0], id=501, title=TITLE + "新进展")])
    monkeypatch.setattr(forum, "candidates_for", lambda *_: {key: other})
    monkeypatch.setattr(protocol.public_tools, "glm_gate", lambda: {"state": "unknown"})
    assert forum.scheduled_panel(db, 2) is None
    monkeypatch.setattr(
        protocol.public_tools, "glm_gate", lambda: {"state": "cooldown", "retry_after": 800}
    )
    clock += timedelta(hours=2)
    assert automation.choose(db, OWNER, clock.astimezone(automation.SHANGHAI), 3, 2) == (
        key,
        "open",
        0,
    )
    with pytest.raises(HTTPException) as exc:
        forum.command(db, OWNER, key, "open", 0)
    assert exc.value.status_code == 429
    original = forum.totals
    monkeypatch.setattr(forum, "totals", lambda db: (*original(db)[:2], 2))
    seq = forum.command(db, OWNER, key, "open", 0, via="scheduler")
    forum.run(key, seq)
    new = next(t for t in view(db)["topics"] if t["id"] == key)
    assert new["history"][0]["panel_reason"] == "glm_429_1305"
    assert [p["model"] for p in new["posts"][:2]] == ["MiniMax-M3.1-Flash", "DeepSeek-Flash"]
    assert new["shared"] and len(calls) == 5 and len(sent) == 2
    assert len(view(db, OTHER)["topics"]) == 1
    clock += timedelta(hours=4)
    assert not forum.glm_pressure(db)


def test_blind_reader_uses_packet_only_and_prefers_another_feed():
    src = {
        "label": "漫游",
        "category": "自由分享",
        "question": TITLE,
        "refs": [{"title": TITLE, "source": feed} for feed in ("a", "a", "b")],
    }
    prompt, _ = protocol.messages(src, [])
    assert "优先核对原题序号 1" in prompt
    blind = protocol.messages(src, [{"body": "主帖私有思路", "source": 3}])
    assert blind == protocol.messages(src, [{"body": "另一种观点", "source": 1}])
    assert "优先核对原题序号 3" in blind[0]
    assert not json.loads(blind[1])["已有观点"]
    single, _ = protocol.messages(dict(src, refs=src["refs"][:1]), [])
    assert "仅有一条原题" in single


def test_glm_recovery_on_real_response_even_if_no_post(throttled_glm, monkeypatch):
    db, _, _ = throttled_glm
    clock = datetime(2025, 1, 6, 0, 43, tzinfo=UTC)
    monkeypatch.setattr(forum, "now", lambda: clock)
    automation.configure(db, OWNER, True)
    automation.tick()
    automation.get_redis_client().pttl = lambda _: -2
    clock += timedelta(minutes=30)
    automation.tick()
    assert forum.glm_pressure(db)
    clock += timedelta(minutes=1)
    t = db.get(forum.Topic, view(db)["topics"][0]["id"])
    forum.append(db, t, "abstained", {"plan": "GLM free API", "http": 200})
    db.flush()
    assert not forum.glm_pressure(db)
    assert forum.scheduled_panel(db, 2) is None


@pytest.mark.parametrize("indexed", [False, True])
def test_forum_body_is_frozen_and_auditable_without_copying_article(setup_forum, monkeypatch, indexed):
    from app.services.agent_forum import material
    from app.services.news._model_loader import NewsArticle

    db, calls = setup_forum
    text = "商户的记录显示，活动仅限周末。\n客流同比增加12%但营业时间也延长。" + (
        "问卷没有覆盖平日，现有调查无法区分散客和观看演出的客人。" * 12
    )
    row = NewsArticle(
        id=5, source="sample", source_id="5", title=TITLE, url="https://news.example.org/a",
        url_hash="test-5", published_at=datetime(2025, 1, 1, 13), full_content=text,
        full_content_fetched_at=datetime(2025, 1, 1, 14), ai_cleanup_status="cleaned",
    )
    from app.services.news.acceptance import stamp

    stamp(row, 'fetch')
    db.add(row)
    db.commit()
    key, seq = start(db)
    t = db.get(forum.Topic, key)
    frozen = forum.ledger(db, t)[0].data["reading"]
    assert frozen[0]["id"] == 5 and len(frozen[0]["sha256"]) == 64
    src = t.source
    altered = dict(src, refs=[dict(src["refs"][0], title="旧题已变更")])
    assert not material.documents(db, [altered, src])
    packet, left = material.packet(src, frozen, {5: text}, material.MAX_CHARS)
    assert protocol.speak(OWNER, packet, [], {"plan": "GLM free API"}) == ("unavailable", None)
    assert left == material.MAX_CHARS - len(text)
    assert material.packet(src, frozen, {5: text + "改变"}, 6000)[0] == src
    assert material.packet(src, frozen, {}, 6000)[0] == src
    assert material.packet(src, frozen, {5: text}, 10)[0] == src
    assert "_text" not in src["refs"][0]
    for field, value in [
        ("title", "变更标题"), ("source", "other"), ("published_at", datetime(2025, 1, 2)),
        ("full_content_fetched_at", None), ("ai_cleanup_status", "failed"),
        ("full_content", text + "请登录后阅读"), ("full_content", text * 30),
        ("full_content", "摘录"), ("full_content", text + " http://example.com"),
        ("url", "https://seekingalpha.com/a"),
    ]:
        before = getattr(row, field)
        setattr(row, field, value)
        db.flush()
        assert not material.documents(db, [src])
        setattr(row, field, before)
    db.commit()
    monkeypatch.setenv("FORUM_STORED_TEXT", "0")
    assert not material.documents(db, [src])
    monkeypatch.setenv("FORUM_STORED_TEXT", "1")
    excerpt = "客流同比增加12%但营业时间也延长"
    raw = {"body": "客流增加12%不能解释原因。", "source": 1, "quote": TITLE, "body_quote": excerpt}
    for change in [
        {"body_quote": None}, {"body_quote": "客流同比增加13%但营业时间也延长"},
        {"body": "客流同比增加15%。"}, {"body": text}, {"body_quote": text},
    ]:
        with pytest.raises(protocol.InvalidPost):
            protocol.checked(json.dumps({**raw, **change}), packet, [])
    with pytest.raises(protocol.InvalidPost):
        protocol.checked(json.dumps(raw), src, [])
    with pytest.raises(protocol.InvalidPost):
        protocol.checked(json.dumps({**raw, "thread": 2}), packet, [], [(src, [])])

    def answer(self, prompt, **kw):
        payload = json.loads(prompt)
        calls.append(payload)
        assert payload["原题"][0]["站内正文"] == text
        assert "只看到了题录" not in kw["system"]
        self.forum_usage = {"model": self.model, "http": 200, "result": "ok"}
        if indexed:
            item = payload["原题"][0]
            code = next(k for k, v in item["正文短引"].items() if v == excerpt + "。")
            return json.dumps({
                "quote_id": item["标题码"], "body_quote_id": code, "source": 1,
                "body": WORDS[len(calls) - 1],
            })
        return json.dumps({**raw, "body": WORDS[len(calls)-1]})

    monkeypatch.setattr(protocol.MiniMaxProvider, "complete", answer)
    forum.run(key, seq)
    assert len(calls) == 4 and not calls[1]["已有观点"]
    db.expire_all()
    visible = view(db, OTHER)["topics"][0]
    expected = excerpt + "。" if indexed else excerpt
    assert len(visible["posts"]) == 4
    assert all(p["body_quote"] == expected and p["body_line"] == 2 for p in visible["posts"])
    assert "问卷没有覆盖" not in json.dumps(visible, ensure_ascii=False)
    assert "问卷没有覆盖" not in json.dumps(view(db), ensure_ascii=False)


def test_two_feeds_share_one_budget_and_distinct_reading_angles():
    from app.services.agent_forum import material

    src = {
        "label": "消费", "category": "专题", "question": TITLE,
        "refs": [{"id": i, "title": TITLE + str(i), "source": s}
                 for i, s in enumerate(["A", "A", "B", "C", "D"])],
    }
    docs = {0: "甲"*6000, 1: "乙"*300, 2: "丙"*6001, 3: "甲"*6000, 4: "丁"*6000}
    pins = material.pin(src, docs)
    assert [row["id"] for row in pins] == [0, 4]
    packet, left = material.packet(src, pins, docs, material.MAX_CHARS)
    assert left == 0
    assert "优先核对原题序号 1" in protocol.messages(packet, [])[0]
    blind, context = protocol.messages(packet, [{"body": "楼主观点"}])
    assert "优先核对原题序号 5" in blind and "楼主观点" not in context
    assert "丙" not in context and "丁" in context
    assert material.packet(src, pins, docs, left)[0] == src


def test_explicit_citation_codes_resolve_only_inside_frozen_article():
    excerpt = "客流增加12%，周末营业时间也延长。"
    text = TITLE + "\n" + excerpt
    ref = {"id": 22, "title": TITLE, "_text": text}
    src = {"label": "文化", "category": "专题", "question": "客流变化？",
           "refs": [ref, dict(ref, id=23)]}
    system, prompt = protocol.messages(src, [])
    first, second = json.loads(prompt)["原题"]
    assert first["站内正文"] == text and list(first["正文短引"].values()) == [excerpt]
    assert "quote_id" in system and "body_quote_id" in system
    raw = {
        "source": 1,
        "quote_id": first["标题码"],
        "body_quote_id": next(iter(first["正文短引"])),
        "body": "客流增加12%，先核对时长。",
    }
    result = protocol.checked(json.dumps(raw), src, [])
    assert result["quote"] == TITLE and result["body_quote"] == excerpt and result["body_line"] == 2
    assert "quote_id" not in result and "body_quote_id" not in result
    for change in [
        {"source": 2}, {"quote_id": second["标题码"]}, {"body_quote_id": None},
        {"body_quote_id": next(iter(second["正文短引"]))}, {"body": "客流增加22%"},
        {"quote": "错误原题"}, {"body_quote": "错误正文"}, {"body_quote_id": []},
    ]:
        with pytest.raises(protocol.InvalidPost):
            protocol.checked(json.dumps({**raw, **change}), src, [])
    changed = dict(src, refs=[dict(ref, _text=text + "后来更正。")])
    with pytest.raises(protocol.InvalidPost):
        protocol.checked(json.dumps(raw), changed, [])
    without_excerpt = {k: v for k, v in raw.items() if k != "body_quote_id"}
    with pytest.raises(protocol.InvalidPost):
        protocol.checked(json.dumps(without_excerpt), src, [])
    # Raw excerpt fallback remains available when a chosen passage has no selector.
    assert protocol.checked(json.dumps(dict(without_excerpt, body_quote=excerpt)), src, []) == result


def test_scheduled_body_panel_blind_reader_and_followups(throttled_glm, monkeypatch):
    db, calls, sent = throttled_glm
    clock = datetime(2025, 1, 6, 0, 43, tzinfo=UTC)
    monkeypatch.setattr(forum, "now", lambda: clock)
    monkeypatch.setenv("FORUM_REQUIRE_BODY", "1")
    monkeypatch.setattr(protocol.public_tools, "glm_gate", lambda: {"state": "cooldown"})
    span = "现场有部分客人出示了演出入场券"
    docs = {5: (span + "。主办方没有公布消费调查。") * 10}
    monkeypatch.setattr(forum.material, "documents", lambda *_: docs)
    fixture = protocol.MiniMaxProvider.complete

    def respond(self, prompt, **kwargs):
        assert span in prompt
        result = json.loads(fixture(self, prompt, **kwargs))
        if len(calls) == 2:
            assert not calls[-1][1]["已有观点"] and WORDS[0] not in prompt
        result.update(body_quote=span)
        if len(calls) > 4:
            result["body"] = "出示票根与餐厅的实际销售额之间，还差一项到店记录。"
        return json.dumps(result)

    monkeypatch.setattr(protocol.MiniMaxProvider, "complete", respond)
    automation.configure(db, OWNER, True)
    automation.tick()
    t = view(db)["topics"][0]
    assert t["history"][0]["panel_reason"] == "verified_body"
    assert [m for m, _ in calls][:2] == ["MiniMax-M3.1-Flash", "DeepSeek-Flash"]
    assert len(calls) == 4 and not sent and t["shared"]
    assert all(post["body_quote"] == span for post in t["posts"])
    assert not t["next_needs_glm"] and len(view(db, OTHER)["topics"]) == 1
    assert not forum.needs_glm(5, t["id"], 1, panel="verified_body")
    assert forum.needs_glm(5, t["id"], 1, panel="dual")
    assert view(db)["calls_left"] == forum.MAX_CALLS - 4
    # A config rollback cannot turn a pinned discussion into a titles-only reply.
    monkeypatch.delenv("FORUM_REQUIRE_BODY")
    docs[5] += "原文已更正。"
    with pytest.raises(HTTPException) as error:
        forum.command(db, OWNER, t["id"], "reply", t["version"])
    assert error.value.status_code == 409 and len(calls) == 4 and not sent
