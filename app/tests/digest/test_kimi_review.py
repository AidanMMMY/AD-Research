import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from types import SimpleNamespace

import httpx
import pytest

from app.services.digest import kimi_review as k
from app.services.digest import review

ROWS = [("T1", "原始公告\n披露销量为四台", "销量上升")]
DUAL = {
    "status": "passed",
    "checks": [{"key": "T1", "status": "pass", "reason": "不应出现"}],
    "total": 1,
}
FIXED = int(datetime(2026, 12, 29, 7, tzinfo=k.SH).timestamp())


@pytest.fixture
def setup(tmp_path, monkeypatch):
    class LedgerClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(k.time.time(), tz)

    monkeypatch.setattr(k, "datetime", LedgerClock)
    monkeypatch.setenv("REPORT_KIMI_ENABLED", "1")
    monkeypatch.setattr(k, "LEDGER", tmp_path / "ledger.sqlite")
    monkeypatch.setattr(k, "SECRET", tmp_path / "credential")
    monkeypatch.setattr(k, "time", SimpleNamespace(time=lambda: FIXED))
    k.SECRET.write_text("test-only")
    with sqlite3.connect(k.LEDGER) as db:
        db.execute(k.SCHEMA)
    calls = []

    def send(token, body):
        calls.append(body)
        return response()

    monkeypatch.setattr(k, "_send", send)
    return calls


def response(status="pass", source=2, model=k.MODEL, finish="stop", content=None):
    data = {"T1": {"status": status, "source": source, "reason": "有可核实依据"}}
    return httpx.Response(
        200,
        json={
            "model": model,
            "usage": {"prompt_tokens": 100, "completion_tokens": 70, "cached_tokens": 12},
            "choices": [
                {"finish_reason": finish, "message": {"content": content or json.dumps(data)}}
            ],
        },
    )


def test_blind_cache_and_charge(setup):
    verdict = k.apply(DUAL, ROWS, "week")
    assert k.approved(verdict)
    assert k.apply(DUAL, ROWS, "week") == verdict
    assert len(setup) == 1 and "不应出现" not in json.dumps(setup, ensure_ascii=False)
    assert verdict["third"]["checks"][0]["quote"] == "披露销量为四台"
    with k._open() as db:
        amount, receipt = db.execute("select amount,receipt from charges").fetchone()
    assert amount == 6060 and json.loads(receipt)["estimated_micro_cny"] == 5920
    assert not k.approved({**verdict, "third": {**verdict["third"], "checks": []}})
    assert not k.approved(DUAL)
    assert not k.approved({**verdict, "coverage_gap": True})


def test_cannot_override_hold_or_bypass_incomplete(setup, monkeypatch):
    for status in ("pending", "restricted", "insufficient", "off"):
        assert "third" not in k.apply({"status": status}, ROWS, "week")
    assert not setup
    held = k.apply({**DUAL, "status": "held"}, ROWS, "week")
    assert held["status"] == "held" and held["third"]["status"] == "passed" and not k.approved(held)
    monkeypatch.delenv("REPORT_KIMI_ENABLED")
    assert k.apply(DUAL, ROWS, "day") == DUAL and k.approved(DUAL)
    assert not k.approved(held)


@pytest.mark.parametrize(
    "args",
    [
        {"source": 0},
        {"source": True},
        {"source": 3},
        {"status": "yes"},
        {"model": "other"},
        {"finish": "length"},
        {"content": "{}"},
        {"content": '{"T1":{},"T1":{}}'},
    ],
)
def test_invalid_result_blocked(setup, monkeypatch, args):
    monkeypatch.setattr(k, "_send", lambda *a: response(**args))
    x = k.apply(DUAL, ROWS, "week")
    assert x["status"] == "pending" and not k.approved(x)


@pytest.mark.parametrize("status", ["unknown", "conflict"])
def test_dissent_blocks_delivery(setup, monkeypatch, status):
    monkeypatch.setattr(k, "_send", lambda *a: response(status=status))
    x = k.apply(DUAL, ROWS, "week")
    assert x["status"] == "held" and x["dual_status"] == "passed" and not k.approved(x)


def test_reservation_race_and_missing_database(setup):
    with ThreadPoolExecutor(6) as pool:
        outcomes = list(pool.map(lambda i: k._reserve(str(i), 3000000, FIXED), range(6)))
    assert outcomes.count(None) == 1
    assert k._reserve("day", 2000001, FIXED + 300)["reason"] == "budget"
    assert k._reserve("next", 2000001, FIXED + 86400) is None
    with k._open() as db:
        db.execute(
            "update charges set amount=50000000 where fingerprint in ('0','1','2','3','4','5','next')"
        )
    assert k._reserve("month", 1, FIXED + 2 * 86400)["reason"] == "budget"
    assert k._reserve("new_month", 1, FIXED + 3 * 86400) is None
    k.LEDGER.unlink()
    assert k.apply(DUAL, ROWS, "day")["third"]["reason"] == "configuration" and not setup


@pytest.mark.parametrize("mode", ["timeout", "rate"])
def test_no_retry_or_secret_leak(setup, monkeypatch, mode):
    def fake(*_):
        setup.append(1)
        if mode == "timeout":
            raise httpx.ReadTimeout("secret-error")
        return httpx.Response(429, headers={"Retry-After": "2000"})

    monkeypatch.setattr(k, "_send", fake)
    first = k.apply(DUAL, ROWS, "day")
    assert first == k.apply(DUAL, ROWS, "day")
    assert k.apply(DUAL, ROWS, "month")["third"]["reason"] == "cooldown"
    assert len(setup) == 1
    with k._open() as db:
        r = db.execute("select * from charges").fetchone()
    assert r[3] == r[4] and r[6] >= FIXED + (900 if mode == "timeout" else 2000)
    assert "secret-error" not in str(r)


def test_periodic_end_to_end_and_archive(setup, monkeypatch):
    monkeypatch.setattr(
        review,
        "verify",
        lambda _, *, indexed: {
            **DUAL,
            "total": 2,
            "checks": [{"key": name, "status": "pass"} for name in ["T1", "OVERVIEW"]],
        },
    )

    def send(token, body):
        setup.append(body)
        return response(
            content=json.dumps(
                {
                    name: {"status": "pass", "source": 1, "reason": "依据来自披露"}
                    for name in ["T1", "OVERVIEW"]
                }
            )
        )

    monkeypatch.setattr(k, "_send", send)
    t = {
        "key": "主题",
        "question": "问题",
        "risk": "风险",
        "evidence": [{"title": "原始披露", "source": "public", "published": "2026-12-22"}],
    }
    p = {
        "topics": [t],
        "headline": "标题",
        "summary": "摘要",
        "truncated": False,
        "days": 7,
        "calendar_days": 7,
        "cutoff": "2026-12-27",
        "period": "week",
    }
    assert "third" not in review.review_radar(dict(p, archive=True)) and not setup
    assert k.approved(review.review_radar(p)) and len(setup) == 1


def test_daily_all_chapters_and_summary(setup, monkeypatch):
    from app.services.digest.prompts import SECTIONS

    monkeypatch.setenv("REPORT_DUAL_REVIEW", "1")
    keys = [item.key for item in SECTIONS] + ["summary"]

    def dual(rows, **kw):
        assert [r[0] for r in rows] == keys
        return {
            "total": len(keys),
            "status": "passed",
            "checks": [{"key": n, "status": "pass"} for n in keys],
        }

    monkeypatch.setattr(review, "verify", dual)

    def send(token, body):
        setup.append(body)
        return response(
            content=json.dumps(
                {name: {"status": "pass", "source": 1, "reason": "需关注披露日"} for name in keys}
            )
        )

    monkeypatch.setattr(k, "_send", send)
    ctx = SimpleNamespace(window_end=datetime.fromtimestamp(FIXED, k.SH), facts={})
    values = SimpleNamespace(
        content_md="\n\n".join("## " + s.title + "\n\n测试原文" for s in SECTIONS),
        summary_md="测试摘要",
    )
    verdict = review.review_daily(ctx, values)
    assert k.approved(verdict) and len(verdict["third"]["checks"]) == 7
    assert len(setup) == 1
    assert k.totals()["today"]["complete"] == 1
    monkeypatch.setattr(k.time, "time", lambda: FIXED + 86400)
    rollover = k.totals()
    assert rollover["today"]["complete"] == 0
    assert rollover["month"]["complete"] == 1
