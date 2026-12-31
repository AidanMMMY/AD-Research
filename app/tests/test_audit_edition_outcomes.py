"""Post-publication checks use fictional members and fixed clock readings."""

from datetime import date, datetime

import pytest

from app.services.discovery_editions import RULE, sessions
from scripts.audit_edition_outcomes import frozen, inspect_path, observation_dates, summarize

WEEK = date(2026, 12, 21)
CN = datetime.fromisoformat("2026-12-29T10:24:36+08:00")
US = datetime.fromisoformat("2026-12-29T00:30:52+08:00")
NOW = datetime.fromisoformat("2026-12-31T22:22:01+08:00")
CODE = "000001.SZ"


@pytest.mark.parametrize(
    "market,pub,start,d5,d20,d60",
    [
        ("US", US, "2026-12-29", "2027-01-06", "2027-01-28", "2027-03-29"),
        ("A股", CN, "2026-12-30", "2027-01-07", "2027-01-28", "2027-04-02"),
    ],
)
def test_publication_and_market_time(market, pub, start, d5, d20, d60):
    dates, n = observation_dates(market, pub, NOW)
    assert [dates[i].isoformat() for i in (0, 5, 20, 60)] == [start, d5, d20, d60]
    assert n == 2
    assert observation_dates(market, pub, pub)[1] == 0
    with pytest.raises(ValueError):
        observation_dates(market, NOW, pub)


def test_strict_open_boundary_and_calendar():
    before = CN.replace(hour=9, minute=29)
    day = before.date()
    assert observation_dates("A股", before, NOW)[0][0] == day
    assert observation_dates("A股", before.replace(minute=30), NOW)[0][0] > day
    with pytest.raises(ValueError):
        observation_dates("US", NOW.replace(year=2028), NOW.replace(year=2028))


def test_empty_issue_and_frozen_validation():
    sample = {"code": CODE, "window": [1.1] * 64}
    recovery = {"id": "recovery", "items": [], "qualified": 0}
    content = {
        "version": RULE,
        "dates": [d.isoformat() for d in sessions("A股", WEEK)],
        "eligible": 15,
        "universe": 20,
        "stories": [{"id": "steady", "items": [sample], "qualified": 1}, recovery],
    }
    assert frozen("A股", WEEK, CN, content) == {"steady": [CODE], "recovery": []}
    assert frozen("A股", WEEK, CN, {"version": RULE, "reason": "insufficient"}) == {}
    with pytest.raises(ValueError):
        frozen("A股", WEEK, CN, {**content, "dates": content["dates"][1:]})
    recovery.update(qualified=1, items=[sample])
    with pytest.raises(ValueError):
        frozen("A股", WEEK, CN, content)
    recovery["items"] = [{**sample, "code": "AAA.US"}]
    with pytest.raises(ValueError):
        frozen("A股", WEEK, CN, content)


def quoted():
    dates, _ = observation_dates("A股", CN, NOW)
    bars = {
        (CODE, d): {
            "close": value,
            "trade_date": d,
            "is_synthetic": False,
            "volume": 1,
            "adj_factor": 1,
            "history": 1,
            "source": "fixture",
            "pre_close": None,
        }
        for d, value in zip(dates, [100, 110, 99, 102, 107, 110, 130], strict=False)
    }
    return dates, bars


def test_horizon_exact_start_no_hindsight_or_survivor_filter():
    dates, bars = quoted()
    cleared = {CODE: [], "000002.SZ": []}
    assert (
        summarize([CODE], dates, 5, bars, set(), input_flags=cleared)[5]["descriptive_only"] is None
    )
    ready = summarize([CODE], dates, 7, bars, {(CODE, dates[6])}, input_flags=cleared)
    assert ready[5]["descriptive_only"] == pytest.approx(
        {"median_change": 0.10, "median_max_drawdown": -0.10}
    )
    assert ready[20]["state"] == "not_due"
    partial = summarize([CODE, "000002.SZ"], dates, 7, bars, set(), input_flags=cleared)[5]
    assert partial["state"] == "held" and partial["descriptive_only"] is None
    assert partial["checks_through_available_close"] == {"no_start": 1, "observed": 1}
    del bars[CODE, dates[2]]
    assert inspect_path(CODE, dates[:6], bars, set()) == ("missing_quote", None)


@pytest.mark.parametrize(
    "change,reason",
    [
        ({"close": 0}, "missing_quote"),
        ({"volume": 0}, "missing_quote"),
        ({"is_synthetic": True}, "missing_quote"),
        ({"history": None}, "unverified_factors"),
        ({"history": 2}, "factor_conflict"),
        ({"history": 9, "adj_factor": 9}, "discontinuity"),
        ({"close": 160}, "discontinuity"),
    ],
)
def test_unsafe_price_paths(change, reason):
    dates, bars = quoted()
    bars[CODE, dates[1]].update(change)
    assert inspect_path(CODE, dates[:6], bars, set()) == (reason, None)
    assert inspect_path(CODE, dates[:6], bars, {(CODE, dates[0])}) == ("corporate_action", None)


def test_freeze_readback_separates_input_drift_from_unverified_factors(monkeypatch):
    from types import SimpleNamespace

    from scripts import audit_edition_outcomes as probe

    dates = [date(2026, 12, d) for d in (17, 18)]
    codes = [str(n) for n in range(6)]
    items = [{"code": c, "window": [50, 110]} for c in codes]

    def select(_db, sql, args):
        assert len(args["codes"]) <= 5
        for code in args["codes"]:
            for d in dates:
                if "history" in sql and code == "3":
                    continue
                if code == "4" and d == dates[1]:
                    continue
                yield SimpleNamespace(
                    etf_code=code,
                    trade_date=d,
                    source="ref",
                    close=110 if d == dates[1] else (101 if code == "2" else 100),
                    adj_factor=2 if d == dates[1] else 1,
                    volume=1,
                    is_synthetic=False,
                )

    monkeypatch.setattr(probe, "_read", select)
    counts = probe.input_audit(
        None, {"dates": list(map(str, dates)), "stories": [{"items": items}]}
    )
    assert counts["matches"] == 9 and counts["unusable"] == 2
    assert counts["unverified_factor"] == 2 and counts["same_factor"] == 8
    assert counts["affected"] == {"2": 1} and counts["max_relative_gap"] == pytest.approx(0.01)
    assert counts["member_flags"] == {
        "0": [],
        "1": [],
        "2": ["different"],
        "3": ["unverified_factor"],
        "4": ["unusable"],
        "5": [],
    }


@pytest.mark.parametrize(
    "reason", ["different", "conflict", "unverified_factor", "unusable", "not_checked"]
)
def test_due_result_held_even_when_subsequent_quotes_are_complete(reason):
    dates, bars = quoted()
    flags = {CODE: [reason, reason]} if reason != "not_checked" else None
    evidence = summarize([CODE], dates, 7, bars, set(), input_flags=flags)
    assert evidence[5]["state"] == "held"
    assert evidence[5]["descriptive_only"] is None
    assert evidence[5]["checks_through_available_close"] == {"observed": 1}
    assert evidence[5]["input_holds_by_reason"] == {reason: 1}
    assert evidence[5]["input_held_members"] == 1
    assert evidence[20]["state"] == "not_due"
    assert evidence[20]["input_holds_by_reason"] == {reason: 1}
    assert (
        summarize([CODE], dates, 7, bars, set(), input_flags={"other": ["different"], CODE: []})[5][
            "state"
        ]
        == "complete"
    )


def test_terminal_normalization_and_small_difference_are_both_held(monkeypatch):
    from types import SimpleNamespace

    from scripts import audit_edition_outcomes as probe

    dates = [date(2026, 9, 25), date(2026, 9, 30), date(2026, 12, 24)]

    def select(_db, sql, args):
        for d, close, factor in zip(
            dates, [1082.28, 1065.11, 1020.0], [1.0, 0.99963501, 0.99979904], strict=True
        ):
            yield SimpleNamespace(
                etf_code="MU.US",
                trade_date=d,
                close=close,
                adj_factor=factor,
                source="fixture",
                volume=5,
                is_synthetic=False,
            )

    monkeypatch.setattr(probe, "_read", select)
    counts = probe.input_audit(
        None,
        {
            "dates": list(map(str, dates)),
            "stories": [{"items": [{"code": "MU.US", "window": [1082.28, 1064.935258, 1020.0]}]}],
        },
    )
    assert counts["matches"] == 1 and counts["different"] == 2
    assert counts["member_flags"] == {"MU.US": ["different"]}
    patterns = counts["drift"]["MU.US"]["by_pattern"]
    assert patterns["product_matches_without_terminal_division"]["dates"] == ["2026-09-25"]
    tiny = patterns["below_close_storage_unit"]
    assert tiny["dates"] == ["2026-09-30"]
    assert tiny["max_absolute_gap"] == 0.000003


def test_two_distinct_input_reasons_do_not_double_count_one_member():
    dates, bars = quoted()
    held = summarize(
        [CODE], dates, 6, bars, set(), input_flags={CODE: ["different", "unverified_factor"]}
    )[5]
    assert held["state"] == "held" and held["input_held_members"] == 1
    assert held["input_holds_by_reason"] == {"different": 1, "unverified_factor": 1}
