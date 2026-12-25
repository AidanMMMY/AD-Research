from types import SimpleNamespace

from apscheduler.events import EVENT_JOB_EXECUTED, EVENT_JOB_MISSED, EVENT_JOB_SUBMITTED

from app.core import scheduler
from app.core.scheduler_activity import PREFIX, SchedulerActivity


def test_reddit_requires_both_credentials_and_can_be_paused(monkeypatch):
    monkeypatch.delenv("REDDIT_SCHEDULER_ENABLED", raising=False)
    monkeypatch.delenv("REDDIT_CLIENT_SECRET", raising=False)
    monkeypatch.setenv("REDDIT_CLIENT_ID", "fixture")
    assert not scheduler._reddit_scheduled()
    monkeypatch.setenv("REDDIT_CLIENT_SECRET", "fixture")
    assert scheduler._reddit_scheduled()
    monkeypatch.setenv("REDDIT_SCHEDULER_ENABLED", "false")
    assert not scheduler._reddit_scheduled()


def test_scheduler_aggregates_exclude_private_values_and_unregistered_ids():
    from unittest.mock import MagicMock

    a = SchedulerActivity()
    sched = MagicMock()
    sched.get_jobs.return_value = [SimpleNamespace(id="example")]
    a.attach(sched)
    for code in [EVENT_JOB_SUBMITTED, EVENT_JOB_EXECUTED, EVENT_JOB_EXECUTED, EVENT_JOB_MISSED]:
        a.record(SimpleNamespace(code=code, job_id="example", retval="private"))
        a.record(SimpleNamespace(code=code, job_id="unregistered"))
    r = MagicMock()
    a.flush(r)
    pipe = r.pipeline.return_value.__enter__.return_value
    counts = {c.args[1]: c.args[2] for c in pipe.hincrby.call_args_list}
    assert counts == {"example:submitted": 1, "example:returned": 2, "example:missed": 1}
    assert pipe.expire.call_args.args[0].startswith(PREFIX)
    assert "private" not in str(pipe.method_calls)
    a.flush(r)
    pipe.execute.assert_called_once()


def test_shared_job_links_and_independent_trigger_counts():
    from app.scripts.scheduler_inventory import links

    assert links("close_score_calculation") == ("shared", ["score_calculation"])
    assert links("a_share_close_reconciliation") == (
        "shared",
        ["etf_close_repair", "a_share_daily_etl", "a_stock_daily_etl"],
    )
    assert links("etf_holdings_quarterly_10_25") == ("shared", ["etf_holdings"])
    assert links("a_stock_discovery") == ("alias", ["a_share_stock_discovery"])
    assert links("news_test") == ("same_id", ["news_test"])
