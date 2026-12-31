from datetime import UTC, datetime

from scripts.audit_scheduler_inventory import build


def report(job, events, logs):
    return next(
        build(
            [{"id": job, "next_run_time": "2026-12-31T18:12:00-05:00"}],
            {job + ":" + k: v for k, v in events.items()},
            logs,
            datetime.now(UTC),
        )
    )


def test_shared_writer_annotated_without_adding_writes_to_second_trigger():
    logs = {"score_calculation": {"runs": 14, "positive": 13, "failed": 1}}
    fallback = report("close_score_calculation", {"submitted": 1, "returned": 1}, logs)
    assert fallback["related_runs_7d"] == 14
    assert fallback["runs_7d"] == fallback["positive_7d"] == 0
    assert fallback["observations"] == "related_only"
    regular = report("score_calculation", {}, logs)
    assert regular["scope"] == "shared" and "prior_failure" in regular["observations"]


def test_alias_and_no_log_cannot_be_mistaken_for_returned_positive_rows():
    alias = report(
        "sw_industry_index_refresh",
        {"submitted": "1", "returned": "1"},
        {
            "sw_industry_index_return": {
                "runs": 1,
                "positive": 1,
                "positive_today": 1,
                "runs_today": 1,
            }
        },
    )
    assert alias["scope"] == "alias" and alias["positive_today"] == 1
    assert alias["next_cn"].startswith("2027-01-01T07:12")
    forum = report("forum_auto_discussion", {"submitted": 2, "returned": 1}, {})
    assert forum["positive_today"] == 0 and forum["trace"].startswith("agent_forum_topic")
    assert set(forum["observations"].split("|")) == {"no_log_7d", "check_boundary"}


def test_failure_is_not_hidden_by_positive_or_partial_runs():
    row = report(
        "task",
        {"submitted": 2, "raised": 1, "returned": 1},
        {
            "task": {
                "runs": 2,
                "runs_today": 2,
                "failed": 1,
                "failed_today": 1,
                "positive": 1,
                "positive_today": 1,
                "partial_today": 1,
            }
        },
    )
    assert set(row["observations"].split("|")) == {
        "scheduler_event",
        "failure_today",
        "partial_today",
    }
