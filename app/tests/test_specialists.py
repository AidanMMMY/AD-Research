from datetime import UTC, datetime, timedelta

from app.api.v1.digest import research_notebooks
from app.models.digest import OpportunityEdition
from app.services.digest import review, revisions, specialists
from app.services.news._model_loader import NewsArticle
from app.tests.news.evidence_sample import checked_story


def test_notebooks_safe_and_frozen(db_session, monkeypatch):
    for flag in ("REPORT_DUAL_REVIEW", "RESEARCH_NOTEBOOKS"):
        monkeypatch.setenv(flag, "1")
    end = datetime(2026, 12, 26, 16)

    def add(i, source, title):
        db_session.add(
            checked_story(NewsArticle(
                id=i,
                source=source,
                source_id=str(i),
                url_hash=str(i),
                url="https://example.org",
                title=title,
                published_at=end - timedelta(hours=1),
                fetched_at=end - timedelta(minutes=10),
            ))
        )

    add(1, "one", "宠物保险新增产品")
    add(2, "two", "养老机构新增床位")
    add(3, "three", "医美机构监管新规")
    add(4, "global_medium_design", "宠物食品不可发送")
    add(5, "first", "《夏夜故事》入围")
    add(6, "other", "宣布《夏夜故事》上映")
    db_session.commit()
    calls = []

    def call(kind, system, data, models):
        calls.append(kind)
        assert "不可发送" not in str(data)
        if kind == "report_evidence":
            return {
                k: {"quote": v.splitlines()[-1][-4:], "finding": "本期仍需进一步观察"}
                for k, v in data.items()
            }
        return {
            k: {"status": "unknown" if k == "pets" else "pass", "reason": "根据标题保留观察"}
            for k in data
        }

    monkeypatch.setattr(review, "_call", call)
    now = datetime(2026, 12, 27, 1, tzinfo=UTC)
    assert specialists.publish(db_session, now)["passed"] == 2
    assert specialists.publish(db_session, now)["skipped"]
    assert calls == ["report_evidence", "report_review"]
    issue = db_session.get(OpportunityEdition, ("field", now.date())).payload
    assert "finding" not in issue["desks"]["pets"]
    assert issue["emerging"][0]["term"] == "夏夜故事"
    assert issue["coverage"] == {"global_medium_design": 1}
    monkeypatch.setattr("app.services.digest.radar.latest_cutoff", lambda _: now.date())
    assert research_notebooks(db_session)["issues"] == [issue]


def test_correction_keeps_original_and_never_sends_archive(db_session, monkeypatch):
    topics = [{"key": k} for k in sorted(revisions.SCOPE)] + [{"key": "争议"}]
    payload = {
        "topics": topics,
        "archive": True,
        "review": {
            "status": "held",
            "checks": [{"key": f"T{i}", "status": "pass"} for i in range(1, 4)],
        },
    }
    db_session.add(OpportunityEdition(period="week", cutoff=revisions.ISSUE, payload=payload))
    db_session.commit()
    monkeypatch.setattr(review, "review_radar", lambda _: {"status": "passed"})
    monkeypatch.setattr(
        revisions.delivery, "enqueue", lambda *_: (_ for _ in ()).throw(AssertionError())
    )
    assert revisions.correct_issue(db_session) == "passed"
    assert revisions.correct_issue(db_session) == "skipped"
    assert (
        len(revisions.current_edition(db_session, "week", revisions.ISSUE).payload["topics"]) == 3
    )
    assert db_session.get(OpportunityEdition, ("week", revisions.ISSUE)).payload == payload


def test_notebook_records_interruption_without_model_payload(db_session, monkeypatch):
    """Publish only checked desks. No retry or indirect calls after a broken batch."""
    from app.services.digest import indirect

    now = datetime(2026, 12, 27, 2, tzinfo=UTC)
    monkeypatch.setenv("REPORT_DUAL_REVIEW", "1")
    monkeypatch.setenv("RESEARCH_NOTEBOOKS", "1")
    for index, title in enumerate(["比亚迪销量", "芯片出口变化", "医美机构监管", "宠物保险覆盖", "养老机构改革"]):
        db_session.add(
            checked_story(NewsArticle(
                id=index + 1, source="one", source_id=str(index), url_hash=str(index),
                url="https://example.org", title=title,
                published_at=datetime(2026, 12, 26, 12), fetched_at=datetime(2026, 12, 26, 13),
            ))
        )
    db_session.commit()
    calls = []

    def call(kind, system, data, models):
        calls.append(kind)
        if len(calls) == 3:
            raise RuntimeError("must-not-store-raw-error")
        if kind == "report_evidence":
            return {
                k: {"quote": v.splitlines()[-1][-4:], "finding": "本期暂时观察"}
                for k, v in data.items()
            }
        return {k: {"status": "pass", "reason": "核对标题通过"} for k in data}

    monkeypatch.setattr(review, "_call", call)
    monkeypatch.setattr(indirect, "assess", lambda *_: 1 / 0)
    result = specialists.publish(db_session, now)
    issue = db_session.get(OpportunityEdition, ("field", now.date())).payload
    assert calls == ["report_evidence", "report_review", "report_evidence"]
    assert result["passed"] == 4
    assert issue["review"] == {
        "status": "pending", "stage": "evidence", "reason": "response", "completed": 4, "total": 5
    }
    assert "must-not-store" not in str(issue)
    assert issue["inspection"]["state"] == "not_started"
    assert specialists.publish(db_session, now)["skip_reason"] == "already_recorded"
    assert len(calls) == 3
