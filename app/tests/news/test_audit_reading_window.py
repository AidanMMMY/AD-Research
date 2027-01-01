"""Offline metadata fixtures without a database, credentials or scheduler."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from scripts.audit_reading_window import bounds, jobs, summarize

A = datetime(2026, 12, 30, 15, 18)
B = A + timedelta(minutes=18)


def article(**changes):
    data = {
        "source": "fixture",
        "content_type": "deep",
        "language": "en",
        "kind": "feed_summary",
        "fetched_at": A,
        "ft": None,
        "tt": None,
        "rt": None,
        "importance": None,
        "has_field": True,
        "has_intro": True,
        "same": False,
        "prefix_only": False,
        "echo": False,
        "title_cache": False,
        "text_cache": False,
        "longer": False,
        "substantial": False,
    }
    return SimpleNamespace(**{**data, **changes})


def test_candidates_do_not_equal_full_originals():
    rows = [
        article(prefix_only=True),
        article(echo=True),
        article(same=True, substantial=True),
        article(longer=True, substantial=True),
        article(has_field=False, has_intro=False),
    ]
    result = summarize(rows, A, B, set(), {})
    assert result["deep"] == result["lang:en"] == result["read"]
    c = result["read"]
    assert (c["field"], c["candidate"], c["distinct_200"], c["same"]) == (4, 2, 1, 1)
    assert c["intro_only"] + c["candidate"] + c["no_material"] == c["new"] == 5
    assert c["summary_undated_field"] == 4


def test_discovery_sources_never_credit_reading():
    result = summarize([article(title_cache=True)], A, B, {"fixture"}, {"fixture": "science"})
    assert result["index"] == result["desk:science"] == {"new": 1, "title_cache": 1}
    assert "read" not in result


def test_arrivals_are_not_writes_and_boundary_is_exclusive():
    rows = [
        article(fetched_at=A - timedelta(hours=1), tt=A, text_cache=True, rt=A, importance=4),
        article(tt=A, text_cache=True, rt=A, importance=5, ft=A + timedelta(seconds=1)),
        article(rt=A, importance=6),
        article(rt=B, importance=1, tt=B, text_cache=True),
    ]
    c = summarize(rows, A, B, set(), {})["read"]
    assert (c["new"], c["text_written"], c["rated"], c["rated_new"]) == (3, 2, 2, 1)
    assert c["stale"] == c["field_after_rating"] == c["rating_incomplete"] == 1
    assert not c["field_by_rating"]


def test_job_whitelist_drops_raw_payloads_and_rejects_bogus_counts():
    rows = [
        (
            "news_full_content_10m",
            A,
            {
                "per_source": {
                    "scheduled": {
                        "processed": 3,
                        "stored": 1,
                        "origin_html": -1,
                        "message": "private",
                    },
                    "article_sources": {"bad/url": {"stored": True, "processed": 1}},
                }
            },
        ),
        ("news_translate_multilingual_1m", B, {"titles": 9, "bodies": 2, "private": 7}),
        ("news_translate_multilingual_1m", B, None),
        ("news_translate_multilingual_1m", None, {"titles": 5}),
    ]
    data = jobs(rows, B)
    assert data["origin:unknown"] == {"processed": 1}
    assert data["retrieval"] == {"processed": 3, "stored": 1, "with_metrics": 1}
    assert data["translation"] == {
        "titles": 9,
        "bodies": 2,
        "with_metrics": 1,
        "no_metrics": 1,
        "unfinished": 1,
    }


def test_scope_requires_offsets_and_bounded_scan():
    a = A.replace(tzinfo=UTC)
    for start, end in ((A, B), (a, a), (a, a + timedelta(hours=25))):
        with pytest.raises(ValueError):
            bounds(start, end)
    assert bounds(a, a + timedelta(days=1))[0] == a


def test_redis_observations_do_not_count_requests_as_writes():
    import json

    from scripts.audit_reading_window import gateway_counts

    start, end = A.replace(tzinfo=UTC), B.replace(tzinfo=UTC)
    at = int(start.timestamp())

    class ReadOnly:
        def lrange(self, key, begin, stop):
            assert begin == 0 and stop == 399
            if key == "r:events":
                event = json.dumps({"at": at, "kind": "rating", "http": 200, "payload": "secret"})
                return [event, event, "invalid"]
            if key == "r:rating_ticks":
                return [json.dumps({"at": at, "outcome": "written"})]
            assert key == "r:outputs"
            return [
                json.dumps({"at": at, "kind": "rating", "selected": 1, "saved": 1, "cached": 0}),
                json.dumps({"at": int(end.timestamp()), "kind": "rating", "selected": 9}),
            ]

    result = gateway_counts(ReadOnly(), "r:", start, end)
    assert result == {
        "rating_ticks": {"written": 1},
        "rating": {"http_200": 2, "requests": 2, "selected": 1, "saved": 1, "cached": 0},
    }


def test_numeric_bounds_are_per_batch_and_missing_telemetry_is_unknown():
    def batch(protected):
        return (
            "news_translate_multilingual_1m",
            A,
            {
                "titles_requested": 5,
                "bodies_requested": 5,
                "protected_fields": protected,
                "title_number_errors": 2,
                "body_number_errors": 1,
            },
        )

    values = jobs([batch(0), batch(9), batch(11)], B)["translation"]
    assert values["numeric_batches"] == values["numeric_error_batches"] == 2
    assert (values["numeric_protected_min"], values["numeric_protected_max"]) == (2, 3)
    assert "padded_number_writes" not in values


def test_subsets_ignore_old_missing_and_inconsistent_counters():
    title = "news_translate_multilingual_1m"
    fetch = "news_full_content_10m"
    current = {
        "source_body_written": 2,
        "longer_feed_written": 1,
        "titles": 5,
        "bodies": 3,
        "partial_wrapper_writes": 0,
    }
    local = {"local_stored": 3, "local_stored_with_dateline": 1}
    data = jobs(
        [
            (title, A, {"source_body_written": 8}),
            (title, A, current),
            (title, A, {"longer_feed_written": 1}),
            (title, A, {"source_body_written": 1, "longer_feed_written": 2}),
            (title, None, current),
            (fetch, A, {"per_source": {"scheduled": local, "article_sources": {"a": local}}}),
            (fetch, A, {"per_source": {"scheduled": {"local_stored": 4}}}),
        ],
        B,
    )
    t = data["translation"]
    assert t["source_body_written"] == 11
    assert t["longer_feed_written"] == t["longer_feed_written_batches"] == 1
    assert t["longer_feed_written_denominator"] == 2
    assert t["partial_wrapper_writes"] == 0 and t["partial_wrapper_writes_batches"] == 1
    assert t["partial_wrapper_writes_denominator"] == 8
    for k in ("retrieval", "origin:a"):
        assert data[k]["local_stored_with_dateline"] == 1
        assert data[k]["local_stored_with_dateline_denominator"] == 3
    assert data["retrieval"]["local_stored"] == 7


def test_window_counts_skip_legacy_unpaced_unfinished_and_conflicting_runs():
    current = {
        "candidates_seen": 1000,
        "candidates_selected": 50,
        "selected_beyond_first": 30,
        "stored_beyond_first": 0,
        "processed": 35,
        "stored": 0,
        "deferred_host": 15,
    }

    def row(values, when=A):
        return ("news_full_content_10m", when, {"per_source": {"scheduled": values}})

    receipts = [
        row({"processed": 50, "stored": 26}),
        row(dict.fromkeys(current, 0) | {"processed": 20, "stored": 9}),
        row(current, None),
        row(current | {"stored_beyond_first": True}),
        row(current | {"stored": 21}),
        row(current | {"stored_beyond_first": 2, "stored": 1}),
        row(current | {"selected_beyond_first": 51}),
    ]
    assert "retrieval_windows" not in jobs(receipts, B)
    receipts.extend([row(current), row(current | {"stored": 10, "stored_beyond_first": 6})])
    assert jobs(receipts, B)["retrieval_windows"] == {
        "batches": 2,
        "scanned": 2000,
        "selected": 100,
        "processed": 70,
        "selected_first": 40,
        "stored_first": 4,
        "selected_beyond_first": 60,
        "stored_beyond_first": 6,
    }


def test_body_window_keeps_historical_missing_denominators_out():
    old = {"bodies": 5, "bodies_requested": 10, "full_field_written": 5}
    valid = {
        "bodies_requested": 4, "bodies": 2, "body_number_errors": 1,
        "full_field_requested": 2, "full_field_written": 1, "full_field_number_errors": 1,
        "source_body_requested": 1, "source_body_written": 1, "source_body_number_errors": 0,
        "excerpt_requested": 1, "excerpt_written": 0, "excerpt_number_errors": 0,
        "restricted_bodies": 6,
    }
    rows = [("news_translate_multilingual_1m", A, d)
            for d in (old, valid, dict(valid, full_field_number_errors=2))]
    out = jobs(rows, B)["translation_body_windows"]
    assert out["batches"] == out["full_field_written"] == 1
    assert out["full_field_requested"] == 2
    assert out["excerpt_written"] == 0
