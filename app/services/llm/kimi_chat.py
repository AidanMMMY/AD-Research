"""Authenticated interactive chat only. Durable, shared and fail-closed prepaid allowance."""

import os
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from app.services.digest.kimi_review import ENDPOINT, SECRET

MODEL = "kimi-k3.2-flash"
PATH = Path("/var/lib/alloy-review/chat-flash.sqlite")
SH = ZoneInfo("Asia/Shanghai")
# Micro-CNY. Count every input at full price, including cache hits. No tools or long TTL.
DAILY, MONTHLY = 2_000_000, 30_000_000
OUTPUT = 4096
INPUT_BYTES = 36_000
MIN_BOUND = 2 * 2048 + 8 * OUTPUT
SCHEMA = """CREATE TABLE chat_calls (
 request TEXT PRIMARY KEY, day TEXT NOT NULL, started INTEGER NOT NULL,
 reserved INTEGER NOT NULL, debit INTEGER NOT NULL,
 state TEXT NOT NULL, until_ts INTEGER NOT NULL DEFAULT 0,
 prompt INTEGER, completion INTEGER
)"""
PAUSED = "全站助手聊天预算暂不足。每日及每月额度按北京时间重置，历史对话仍可查看。"
UNAVAILABLE = "Kimi 助手暂不可用，未切换到其他模型。请稍后再试。"


class ChatUnavailable(RuntimeError):
    pass


def enabled():
    return os.getenv("KIMI_MEMBER_CHAT") == "1"


def provision():
    """Operator init once, never auto-create a blank budget after a storage failure."""
    fd = os.open(PATH, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    with closing(_open()) as db, db:
        db.execute(SCHEMA)


def _open():
    return sqlite3.connect(f"file:{PATH}?mode=rw", uri=True, timeout=3)


def _limits(db, now, bound):
    day = datetime.fromtimestamp(now, SH).date().isoformat()
    today, month = db.execute(
        "SELECT coalesce(sum(CASE WHEN day=? THEN debit ELSE 0 END),0),"
        "coalesce(sum(debit),0) FROM chat_calls WHERE day LIKE ?",
        (day, day[:7] + "%"),
    ).fetchone()
    if max(today + bound - DAILY, month + bound - MONTHLY) > 0:
        raise ChatUnavailable(PAUSED)
    if db.execute(
        "SELECT 1 FROM chat_calls WHERE state='hold' OR until_ts>? LIMIT 1", (now,)
    ).fetchone():
        raise ChatUnavailable(UNAVAILABLE)
    return day


def state():
    if not enabled():
        return "unconfigured"
    try:
        if not SECRET.is_file() or not SECRET.stat().st_size:
            return "unconfigured"
        with closing(_open()) as db:
            _limits(db, int(time.time()), MIN_BOUND)
        return "available"
    except ChatUnavailable as exc:
        return "chat_budget" if str(exc) == PAUSED else "cooldown"
    except (OSError, sqlite3.Error):
        return "unconfigured"


def _reserve(key, now, bound):
    with closing(_open()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        day = _limits(db, now, bound)
        # Cross-process single flight. Unknown results keep their full charge.
        if db.execute(
            "SELECT 1 FROM chat_calls WHERE request=? OR (state='pending' AND started>?)",
            (key, now - 120),
        ).fetchone():
            raise ChatUnavailable("已有助手请求正在处理或本次请求已提交，请先查看会话。")
        db.execute(
            "INSERT INTO chat_calls(request,day,started,reserved,debit,state) VALUES(?,?,?,?,?,'pending')",
            (key, day, now, bound, bound),
        )


def _send(token, body):
    with httpx.Client(
        timeout=httpx.Timeout(65, connect=8), trust_env=False, follow_redirects=False
    ) as client:
        return client.post(ENDPOINT, headers={"Authorization": "Bearer " + token}, json=body)


def reply(messages, system, request):
    """A single authenticated foreground turn. Never cache content or use a fallback."""
    if not enabled() or not request or not messages or messages[-1]["role"] != "user":
        raise ChatUnavailable(UNAVAILABLE)
    prompt = [{"role": "system", "content": system}, *messages]
    size = sum(len(m["content"].encode()) for m in prompt)
    if size > INPUT_BYTES or len(prompt) > 21:
        raise ChatUnavailable("对话内容过长，请缩短问题或新建会话。")
    # Byte-level upper estimate plus message framing. Keep the full reservation on ambiguity.
    bound = (size + 2048) * 2 + OUTPUT * 8
    key = str(request)
    body = {
        "model": MODEL,
        "messages": prompt,
        "reasoning_effort": "low",
        "max_completion_tokens": OUTPUT,
    }
    try:
        token = SECRET.read_text().strip()
        if not token:
            raise ChatUnavailable(UNAVAILABLE)
        _reserve(key, int(time.time()), bound)
    except (OSError, sqlite3.Error) as exc:
        raise ChatUnavailable(UNAVAILABLE) from exc
    status = "uncertain"
    debit = bound
    inp = out = None
    wait = 60
    answer = None
    try:
        res = _send(token, body)
        if res.status_code == 200:
            data = res.json()
            usage = data["usage"]
            i, o = usage["prompt_tokens"], usage["completion_tokens"]
            if (
                data.get("model") != MODEL
                or type(i) is not int
                or type(o) is not int
                or i <= 0
                or o <= 0
                or i > size + 2048
                or o > OUTPUT
                or usage.get("total_tokens") != i + o
            ):
                status = "hold"
                raise ChatUnavailable(UNAVAILABLE)
            inp, out = i, o
            debit = i * 2 + o * 8
            item = data["choices"][0]
            value = item["message"]["content"]
            if (
                item["finish_reason"] == "stop"
                and isinstance(value, str)
                and value.strip()
                and "<think" not in value.lower()
                and "</think" not in value.lower()
            ):
                status, answer, wait = "ok", value.strip(), 0
            else:
                status = "invalid"
        elif res.status_code in (400, 401, 402, 403, 404, 422, 429):
            status = "denied"
            retry = res.headers.get("Retry-After", "")
            wait = max(60, int(retry) if retry.isdigit() and len(retry) < 9 else 300)
    except (
        httpx.HTTPError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
        ChatUnavailable,
    ):
        pass
    try:
        with closing(_open()) as db, db:
            changed = db.execute(
                "UPDATE chat_calls SET debit=?,state=?,until_ts=?,prompt=?,completion=? "
                "WHERE request=? AND state='pending'",
                (debit, status, int(time.time()) + wait if wait else 0, inp, out, key),
            )
            if changed.rowcount != 1:
                raise ChatUnavailable(UNAVAILABLE)
    except sqlite3.Error as exc:
        raise ChatUnavailable(UNAVAILABLE) from exc
    if not answer:
        raise ChatUnavailable(UNAVAILABLE)
    return answer
