"""Translation health reports batch writes, never estimates provider traffic."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.api.v1 import news
from app.models.etl import ETLLog

JOB = "news_translate_multilingual_1m"


def sample(db, now):
    for age, status, count, reason, error in [
        (61, "success", 300, None, None),
        (60, "success", 12, None, None),
        (32, "failed", 0, None, "TrialPaused"),
        (30, "failed", 0, None, "BatchRejected"),
        (16, "skipped", 0, "generation_busy", None),
        (11, "skipped", 0, "subscription_cooldown", None),
        (10, "success", None, None, None),
        (7, "success", 2, None, None),
        (6, "success", 0, None, None),
        (4, "skipped", 0, "sensitive", None),
        (3, "failed", 0, None, "sensitive"),
        (-1, "success", 99, None, None),
    ]:
        at = now - timedelta(minutes=age)
        db.add(
            ETLLog(
                job_name=JOB,
                status=status,
                start_time=at - timedelta(seconds=1),
                end_time=at,
                records_count=count,
                error_msg=error,
                extra_data={"reason": reason},
            )
        )
    db.add(ETLLog(job_name=JOB, status="running", start_time=now, end_time=None))
    db.add(
        ETLLog(
            job_name="news_cninfo_10m",
            status="failed",
            start_time=now,
            end_time=now,
            error_msg="sensitive",
        )
    )
    db.commit()


def test_rolling_completed_translation_batches_are_not_model_calls(db_session):
    now = datetime.now(UTC)
    assert news._translation_window(db_session, now)["completed"] == 0
    sample(db_session, now)
    window = news._translation_window(db_session, now)
    assert window == {
        "completed": 10,
        "written": 14,
        "unknown_counts": 1,
        "failed": 3,
        "rejected": 1,
        "skipped": 3,
        "cooldown": 1,
        "busy": 1,
        "last_write_at": (now - timedelta(minutes=7)).isoformat(timespec="seconds"),
    }


def test_only_admin_receives_worker_diagnostics(db_session, monkeypatch):
    sample(db_session, datetime.now(UTC))
    monkeypatch.setattr(news, "get_scheduler_jobs", lambda: [{"id": JOB}])
    monkeypatch.setattr(news, "_NEWS_SOURCES", ["cninfo"])
    regular = news.news_health(db_session, SimpleNamespace(role="user"))
    assert regular["workers"] == [] and "sensitive" not in str(regular)
    assert regular["sources"][0]["latest_etl"]["status"] == "failed"
    admin = news.news_health(db_session, SimpleNamespace(role="admin"))
    assert admin["workers"][0]["translation_60m"]["rejected"] == 1
    assert "sensitive" not in str(admin)


def test_health_route_requires_login_and_separates_admin_window(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine(f"sqlite:///{tmp_path / 'news.db'}")
    ETLLog.__table__.create(engine)
    news.NewsArticle.__table__.create(engine)
    factory = sessionmaker(bind=engine)
    with factory() as session:
        sample(session, datetime.now(UTC))
    monkeypatch.setattr(news, "get_scheduler_jobs", lambda: [{"id": JOB}])
    monkeypatch.setattr(news, "_NEWS_SOURCES", ["cninfo"])
    api = FastAPI()
    api.include_router(news.router, prefix="/api/v1/news")

    def local_db():
        with factory() as db:
            yield db

    api.dependency_overrides[news.get_db] = local_db
    with TestClient(api) as client:
        assert client.get("/api/v1/news/health").status_code in (401, 403)
        for role in ("admin", "user"):
            api.dependency_overrides[news.get_current_user] = lambda role=role: SimpleNamespace(
                role=role
            )
            response = client.get("/api/v1/news/health")
            assert response.status_code == 200
            assert "sensitive" not in response.text
            assert bool(response.json()["workers"]) == (role == "admin")
    engine.dispose()
