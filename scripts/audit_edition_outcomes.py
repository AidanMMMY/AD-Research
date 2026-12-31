"""Read-only weekly cohort audit. Observation only, no trading or publication.

python -m scripts.audit_edition_outcomes [YYYY-MM-DD]  # Monday of frozen week
Always evaluates as of the current database snapshot, never a simulated past.
"""

import argparse
import json
import re
from collections import Counter
from datetime import date, datetime, time, timedelta
from math import isfinite
from statistics import median
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, text

from app.core.calendar import is_trading_day
from app.core.us_calendar import is_closed
from app.data.adjustment_quality import suspect
from app.services.discovery_editions import LIMIT, MARKETS, RULE, previous_week, sessions

HORIZONS = (5, 20, 60)
ZONES = {"US": ZoneInfo("America/New_York"), "A股": ZoneInfo("Asia/Shanghai")}
BARS = """
SELECT b.etf_code, b.trade_date, b.close, b.adj_factor, b.volume, b.is_synthetic, b.pre_close,
       h.adj_factor AS history, h.source
FROM instrument_daily_bar b
LEFT JOIN adj_factor_history h ON b.etf_code=h.etf_code AND b.trade_date=h.trade_date
WHERE b.etf_code IN :codes AND b.trade_date BETWEEN :start AND :end
"""
ACTIONS = """
SELECT etf_code,action_date FROM etf_corporate_action
WHERE etf_code IN :codes AND action_date BETWEEN :start AND :end
"""


def observation_dates(market, published, now):
    """First session *opening* strictly after publication, then 5/20/60 closes."""
    if not published.tzinfo or not now.tzinfo or published > now:
        raise ValueError("Invalid publication time")
    tz = ZONES[market]
    day = published.astimezone(tz).date()
    dates = []
    for _ in range(130):
        if market == "US" and day.year not in (2026, 2027, 2028):
            raise ValueError("US calendar unknown")
        opened = not is_closed(day) if market == "US" else is_trading_day(day)
        if opened and datetime.combine(day, time(9, 30), tz) > published:
            dates.append(day)
            if len(dates) == 61:
                break
        day += timedelta(days=1)
    if len(dates) != 61:
        raise ValueError("Insufficient calendar")
    # A conservative regular close also avoids premature use of early-close days.
    closed = sum(datetime.combine(d, time(16 if market == "US" else 15), tz) <= now for d in dates)
    return dates, closed


def frozen(market, week, published, content):
    if content["version"] != RULE or week != previous_week(published):
        raise ValueError("Unknown freeze rules or publication week")
    if content.get("reason"):
        if content.get("stories"):
            raise ValueError("Contradictory issue")
        return {}
    expected = sessions(market, week)
    if len(expected) != 64 or content["dates"] != [d.isoformat() for d in expected]:
        raise ValueError("Freeze calendar mismatch")
    if (
        content["eligible"] < 10
        or not content["eligible"] <= content["universe"] <= 2 * content["eligible"]
    ):
        raise ValueError("Inconsistent eligibility")
    seen = set()
    stories = {}
    for story in content["stories"]:
        key = story["id"]
        if (
            key in stories
            or key not in ("steady", "recovery")
            or len(story["items"]) != min(LIMIT, story["qualified"])
        ):
            raise ValueError("Unknown or oversized story")
        stories[key] = []
        for item in story["items"]:
            code = item["code"]
            pattern = r"[A-Z0-9.-]+\.US" if market == "US" else r"[0-9]{6}\.(SH|SZ|BJ)"
            if code in seen or not re.fullmatch(pattern, code):
                raise ValueError("Duplicate or cross-market member")
            if len(item["window"]) != 64 or not all(valid(v) for v in item["window"]):
                raise ValueError("Incomplete frozen prices")
            seen.add(code)
            stories[key].append(code)
    if (
        len(stories) != 2
        or sum(story["qualified"] for story in content["stories"]) > content["eligible"]
    ):
        raise ValueError("Inconsistent selection")
    return stories


def valid(v):
    return v is not None and not isinstance(v, bool) and isfinite(v) and v > 0


def inspect_path(code, days, bars, actions):
    """One complete path. Never forward-fill or choose a later entry for missing quotes."""
    if not days:
        return "entry_pending", None
    if any(code == c and days[0] <= day <= days[-1] for c, day in actions):
        return "corporate_action", None
    values = []
    previous = None
    missing_history = False
    for day in days:
        row = bars.get((code, day))
        if (
            not row
            or row["is_synthetic"] is not False
            or not valid(row["close"])
            or not valid(row["volume"])
        ):
            return ("no_start" if previous is None else "missing_quote"), None
        factor = row["adj_factor"]
        if not valid(factor) or (row["history"] is not None and row["history"] != factor):
            return "factor_conflict", None
        missing_history |= not (row["source"] or "").strip() or row["history"] is None
        value = float(row["close"]) * float(factor)
        if not valid(value):
            return "invalid_value", None
        if previous and (
            suspect(
                code,
                previous["trade_date"],
                day,
                previous["close"],
                row["close"],
                previous["adj_factor"],
                factor,
                row["pre_close"],
            )
            or abs(value / values[-1] - 1) > 0.35
        ):
            return "discontinuity", None
        values.append(value)
        previous = row
    if missing_history:
        return "unverified_factors", None
    peak = values[0]
    worst = 0.0
    for value in values:
        peak = max(peak, value)
        worst = min(worst, value / peak - 1)
    return "observed", (values[-1] / values[0] - 1, worst)


def summarize(codes, dates, closed, bars, actions, *, input_flags=None):
    """An intact later price path cannot rehabilitate an unverified selection."""
    held = Counter()
    held_members = 0
    for code in codes:
        reasons = (input_flags or {}).get(code)
        if reasons is None or reasons:
            held_members += 1
        if reasons is None:
            held["not_checked"] += 1
        else:
            held.update(set(reasons))
    out = {}
    for h in HORIZONS:
        due = closed > h
        checks = [inspect_path(c, dates[: min(closed, h + 1)], bars, actions) for c in codes]
        values = [v for _, v in checks if v is not None]
        stats = None
        if due and codes and not held and len(values) == len(codes):
            stats = {
                "median_change": median(v[0] for v in values),
                "median_max_drawdown": median(v[1] for v in values),
            }
        out[h] = {
            "target": dates[h],
            "state": "not_due" if not due else "complete" if stats else "held",
            "input_held_members": held_members,
            "input_holds_by_reason": dict(held),
            "checks_through_available_close": Counter(k for k, _ in checks),
            "descriptive_only": stats,
        }
    return out


def _read(db, sql, args):
    return db.execute(text(sql).bindparams(bindparam("codes", expanding=True)), args)


def input_audit(db, content):
    """Compare current data with frozen inputs. Never update the issue or score."""
    dates = [date.fromisoformat(d) for d in content["dates"]]
    samples = {i["code"]: i["window"] for story in content["stories"] for i in story["items"]}
    counts = Counter()
    divergent = Counter()
    flags = {code: set() for code in samples}
    drift = {}
    largest = 0.0
    for i in range(0, len(samples), 5):
        args = {"codes": list(samples)[i : i + 5], "start": dates[0], "end": dates[-1]}
        quotes = _read(
            db,
            "SELECT etf_code,trade_date,close,adj_factor,volume,is_synthetic FROM instrument_daily_bar WHERE etf_code IN :codes AND trade_date BETWEEN :start AND :end",
            args,
        )
        bars = {(r.etf_code, r.trade_date): r for r in quotes}
        history = _read(
            db,
            "SELECT etf_code,trade_date,adj_factor,source FROM adj_factor_history WHERE etf_code IN :codes AND trade_date BETWEEN :start AND :end",
            args,
        )
        factors = {(r.etf_code, r.trade_date): r for r in history}
        for code in args["codes"]:
            last = bars.get((code, dates[-1]))
            for d, v in zip(dates, samples[code], strict=True):
                key = (code, d)
                bar = bars.get(key)
                factor = factors.get(key)
                if (
                    not last
                    or last.is_synthetic is not False
                    or not all(valid(k) for k in [last.close, last.adj_factor, last.volume])
                    or not bar
                    or bar.is_synthetic is not False
                    or not all(valid(k) for k in [bar.close, bar.adj_factor, bar.volume])
                ):
                    counts["unusable"] += 1
                    flags[code].add("unusable")
                    continue
                value = round(float(bar.close) * float(bar.adj_factor) / float(last.adj_factor), 6)
                counts["matches" if value == v else "different"] += 1
                if value != v:
                    divergent[code] += 1
                    largest = max(largest, abs(value / v - 1))
                    flags[code].add("different")
                    # Diagnostic controls only. None changes the six-decimal match rule.
                    delta = round(abs(value - v), 6)
                    unscaled = round(float(bar.close) * float(bar.adj_factor), 6)
                    if unscaled == v and last.adj_factor != 1:
                        kind = "product_matches_without_terminal_division"
                    elif delta < 0.0001:
                        kind = "below_close_storage_unit"
                    else:
                        kind = "other"
                    detail = drift.setdefault(
                        code,
                        {
                            "end_factor": str(last.adj_factor),
                            "by_pattern": {},
                        },
                    )
                    pattern = detail["by_pattern"].setdefault(
                        kind,
                        {
                            "dates": [],
                            "max_absolute_gap": 0.0,
                            "max_relative_gap": 0.0,
                            "example": {
                                "frozen": v,
                                "recomputed": value,
                                "close": str(bar.close),
                                "factor": str(bar.adj_factor),
                            },
                        },
                    )
                    pattern["dates"].append(d.isoformat())
                    pattern["max_absolute_gap"] = max(pattern["max_absolute_gap"], delta)
                    pattern["max_relative_gap"] = max(
                        pattern["max_relative_gap"], abs(value / v - 1)
                    )
                if not factor or factor.adj_factor is None or not (factor.source or "").strip():
                    counts["unverified_factor"] += 1
                    flags[code].add("unverified_factor")
                elif factor.adj_factor != bar.adj_factor:
                    counts["conflict"] += 1
                    flags[code].add("conflict")
                else:
                    counts["same_factor"] += 1
    return {
        **counts,
        "affected": dict(divergent),
        "drift": drift,
        "member_flags": {code: sorted(reasons) for code, reasons in flags.items()},
        "max_relative_gap": largest if divergent else None,
    }


def audit(db, week=None):
    db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
    db.execute(text("SET LOCAL statement_timeout = '4s'"))
    db.execute(text("SET LOCAL lock_timeout = '1s'"))
    db.execute(text("SET LOCAL max_parallel_workers_per_gather = 0"))
    now = db.scalar(text("SELECT CURRENT_TIMESTAMP")).astimezone(ZONES["A股"])
    week = week or previous_week(now)
    if week.weekday() != 0 or week > previous_week(now):
        raise ValueError("Select a completed week starting Monday")
    report = {"read_at": now, "week": week, "benchmark": "not_frozen", "markets": {}}
    for market in MARKETS:
        target = report["markets"][market] = {}
        inventory = db.execute(
            text("SELECT count(*),min(week),max(week) FROM discovery_edition WHERE market=:market"),
            {"market": market},
        ).one()
        target.update(issues=inventory[0], earliest=inventory[1], latest=inventory[2])
        issue = db.execute(
            text(
                "SELECT published_at,content FROM discovery_edition WHERE market=:market AND week=:week"
            ),
            {"market": market, "week": week},
        ).one_or_none()
        if issue is None:
            target["status"] = "no_issue"
            continue
        pub, content = issue
        target.update(
            published_at=pub.astimezone(ZONES["A股"]),
            universe=content.get("universe"),
            eligible=content.get("eligible"),
            reason=content.get("reason"),
        )
        try:
            groups = frozen(market, week, pub, content)
            dates, closed = observation_dates(market, pub, now)
        except (ValueError, KeyError, TypeError, OverflowError):
            target["status"] = "invalid_freeze_or_calendar"
            continue
        codes = [code for members in groups.values() for code in members]
        if not codes:
            target["status"] = "no_selection"
            continue
        target.update(status="frozen", cutoff=content["dates"][-1], start=dates[0], closed=closed)
        target["input_readback"] = input_audit(db, content)
        rows = {}
        actions = set()
        if closed:
            args = {"codes": codes, "start": dates[0], "end": dates[closed - 1]}

            actions = set(_read(db, ACTIONS, args))
            for row in _read(db, BARS, args).mappings():
                key = (row["etf_code"], row["trade_date"])
                if key in rows:
                    raise ValueError("Duplicate price")
                rows[key] = row
        target["stories"] = {
            k: {
                "n": len(v),
                "horizons": summarize(
                    v,
                    dates,
                    closed,
                    rows,
                    actions,
                    input_flags=target["input_readback"]["member_flags"],
                ),
            }
            for k, v in groups.items()
        }
    return report


if __name__ == "__main__":
    from app.core.database import SessionLocal

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("week", type=date.fromisoformat, nargs="?")
    with SessionLocal() as session:
        print(json.dumps(audit(session, parser.parse_args().week), ensure_ascii=False, default=str))
