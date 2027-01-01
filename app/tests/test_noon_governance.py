from datetime import UTC, date, datetime, timedelta

import pytest

from app.models.etf import ETFHolding, ETFInfo
from app.models.etl import ETLLog
from app.services.etf_service import ETFService
from app.services.news._model_loader import NewsArticle
from app.services.news.scheduler_jobs import _poll_cooldown


def test_missing_disclosure_is_not_a_sale_or_zero(db_session):
    db = db_session
    db.add(ETFInfo(code="F", name="Fund"))
    days = [date(2026, m, 30) for m in (4, 6, 9)]
    for day, weight in zip(days, [0, 0, None], strict=True):
        db.add(
            ETFHolding(
                etf_code="F",
                holding_code="X",
                snapshot_date=day,
                holdings_as_of_date=day,
                weight=weight,
            )
        )
    db.commit()
    service = ETFService(db)
    assert [r["total_weight"] for r in service.list_holdings_snapshots("F")] == [None, 0, 0]
    assert service.diff_holdings("F", days[0], days[1])["total_weight_change"] == 0
    result = service.diff_holdings("F", days[1], days[2])
    assert result["entries"][0]["status"] == "unknown"
    assert result["unknown_count"] == 1 and result["decreased_count"] == 0
    assert result["total_weight_change"] is None and result["from_total_weight"] == 0


@pytest.mark.parametrize("failures, minutes", [(3, 30), (6, 120), (10, 720), (14, 1440)])
def test_outage_probes_follow_elapsed_time_and_reset(db_session, failures, minutes):
    now = datetime.now(UTC)
    job = "news_coindesk_5m"
    for i in range(failures):
        db_session.add(
            ETLLog(
                job_name=job,
                status="failed",
                error_msg="HTTP 403",
                start_time=now - timedelta(minutes=minutes - 1 + 60 * i),
            )
        )
    db_session.add(ETLLog(job_name=job, status="skipped", start_time=now))
    db_session.commit()
    assert _poll_cooldown(db_session, job) == "http_403_cooldown"
    assert _poll_cooldown(db_session, "other") is None
    for row in db_session.query(ETLLog).filter_by(status="failed"):
        row.start_time -= timedelta(minutes=2)
    db_session.commit()
    assert _poll_cooldown(db_session, job) is None
    db_session.add(ETLLog(job_name=job, status="success", start_time=now))
    db_session.commit()
    assert _poll_cooldown(db_session, job) is None


def test_shared_rating_queue_avoids_live_rows_and_repeat_claims(db_session, monkeypatch):
    from app.services.news.sentiment import scheduler_sentiment as jobs

    class Claims:
        def __init__(self):
            self.keys = set()

        def pipeline(self, **kwargs):
            self.result = []
            return self

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def set(self, key, value, nx, ex):
            assert nx and ex == 900
            self.result.append(key not in self.keys)
            self.keys.add(key)

        def execute(self):
            return self.result

    claims = Claims()
    monkeypatch.setattr(jobs, "get_redis_client", lambda: claims)
    from app.services.news.acceptance import stamp

    content = "Complete news. " * 20
    for i in range(65):
        row = NewsArticle(
            id=i + 1,
            source="test",
            source_id=str(i),
            url=str(i),
            url_hash=str(i),
            title="news",
            full_content=content,
            ai_cleanup_status="cleaned",
            full_content_fetched_at=datetime(2026, 1, 1),
            published_at=datetime(2026, 1, 1),
        )
        stamp(row, "fetch")
        db_session.add(row)
    db_session.commit()
    live = jobs._claim_articles(db_session, 60, None)
    old = jobs._claim_articles(db_session, 5, ["test"])
    assert len(live) == 60 and len(old) == 5
    assert old[0]["body"] == content and old[0]["id"] == 5
    assert jobs._claim_articles(db_session, 60, None) == []
    assert jobs._claim_articles(db_session, 5, ["test"]) == []
