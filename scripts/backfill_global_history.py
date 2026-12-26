"""Review and prepend a single global equity index. See docs/dev-notes/20261227-index-history.md."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import insert, select, text

# Independent pins protect against accidental registry remapping (notably IXIC vs NDX).
# No FX, funds, futures, retired series or close-only macro fallback.
MARKETS = {
    "global_sp500": ("^GSPC", "XNYS", "America/New_York"),
    "global_dow": ("^DJI", "XNYS", "America/New_York"),
    "global_nasdaq": ("^IXIC", "XNAS", "America/New_York"),
    "global_ndx": ("^NDX", "XNAS", "America/New_York"),
    "global_hsi": ("^HSI", "XHKG", "Asia/Hong_Kong"),
    "global_n225": ("^N225", "XTKS", "Asia/Tokyo"),
    "global_dax": ("^GDAXI", "XETR", "Europe/Berlin"),
    "global_cac": ("^FCHI", "XPAR", "Europe/Paris"),
    "global_ftse": ("^FTSE", "XLON", "Europe/London"),
    "global_asx": ("^AXJO", "XASX", "Australia/Sydney"),
    "global_twse": ("^TWII", "XTAI", "Asia/Taipei"),
    "global_kospi": ("^KS11", "XKRX", "Asia/Seoul"),
    "global_sensex": ("^BSESN", "XBOM", "Asia/Kolkata"),
    "global_nifty": ("^NSEI", "XNSE", "Asia/Kolkata"),
}
OHLC = ("open", "high", "low", "close")
EARLIEST = date(2000, 1, 1)
OVERLAP = 60


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(value):
    raw = json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def identity(code):
    ticker, exchange, tz = MARKETS[code]
    return {"code": code, "ticker": ticker, "exchange": exchange, "timezone": tz}


def floor_date(code):
    return date(2000, 4, 3) if code == "global_asx" else EARLIEST


def save(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, allow_nan=False)


def calendar_file(code, start, end):
    import exchange_calendars as xc  # optional, on the review machine only

    exchange = MARKETS[code][1]
    require(exchange in xc.get_calendar_names(), f"Provide reviewed {exchange} sessions")
    calendar = xc.get_calendar(exchange, start=start.isoformat(), end=end.isoformat())
    return dict(
        **identity(code),
        start=start.isoformat(),
        end=end.isoformat(),
        reference=f"exchange_calendars {xc.__version__}",
        dates=[day.date().isoformat() for day in calendar.sessions],
    )


def check_registry(code):
    from app.data.providers.yfinance_indices_provider import GLOBAL_INDEX_REGISTRY

    entries = [m for m in GLOBAL_INDEX_REGISTRY if m.code == code or m.ticker == MARKETS[code][0]]
    require(len(entries) == 1, "ambiguous or absent registry")
    meta = entries[0]
    require(
        meta.code == code and meta.ticker == MARKETS[code][0] and not meta.invert_value,
        "registry mismatch",
    )
    return meta


def snapshot(code, start, last):
    import yfinance as yf

    from app.data.providers.yfinance_indices_provider import _frame_to_bars

    meta = check_registry(code)
    # Same daily adjustment and volume semantics as the scheduled provider.
    frame = yf.Ticker(meta.ticker).history(
        start=start.isoformat(),
        end=(last + timedelta(days=1)).isoformat(),
        interval="1d",
        auto_adjust=True,
        repair=False,
        rounding=False,
        raise_errors=True,
    )
    require(frame is not None and not frame.empty, "empty provider response")
    tz = str(frame.index.tz).replace("Asia/Calcutta", "Asia/Kolkata")
    require(
        tz == MARKETS[code][2] and (frame.index == frame.index.normalize()).all(),
        "unexpected exchange timezone or intraday bar",
    )
    if "Volume" in frame:
        for v in frame["Volume"].dropna():
            require(0 <= v < 2**53 and float(v).is_integer(), "invalid raw volume")
    rows = _frame_to_bars(frame, meta)
    require(len(rows) == len(frame), "dropped rows")
    return dict(
        **identity(code),
        source="yfinance",
        interval="1d",
        auto_adjust=True,
        start=start.isoformat(),
        end=last.isoformat(),
        rows=rows,
    )


def read_history(db, code):
    from app.models.global_index_bar import GlobalIndexDailyBar as Bar

    records = db.execute(select(Bar.__table__).where(Bar.code == code).order_by(Bar.trade_date))
    rows = []
    for record in records.mappings():
        require(record["source"] == "yfinance", "mixed or unexpected OHLC source")
        row = dict(record)
        row["trade_date"] = row["trade_date"].isoformat()
        row["fetched_at"] = row["fetched_at"].isoformat() if row["fetched_at"] else None
        rows.append(row)
    require(len(rows) >= OVERLAP, "not enough stored bars for a reliable overlap")
    return rows


def validate(code, row):
    require(set(row) == {"code", "trade_date", "source", *OHLC, "volume"}, "wrong fields")
    require(row["code"] == code and row["source"] == "yfinance", "wrong series")
    d = row["trade_date"]
    require(date.fromisoformat(d).isoformat() == d, "expected ISO local date")
    o, h, low, c = values = [row[k] for k in OHLC]
    require(
        all(type(x) in (float, int) and math.isfinite(x) and x > 0 for x in values)
        and low <= min(o, c) <= max(o, c) <= h,
        f"invalid OHLC {d}",
    )
    volume = row["volume"]
    require(volume is None or (type(volume) is int and 0 < volume < 2**53), f"volume {d}")


def plan(code, start, old, snap, sessions=None):
    """Produce a deterministic review. Calendar mismatches never receive a write ticket."""
    require(start >= floor_date(code), "before permitted history")
    require(
        all(snap[k] == v for k, v in identity(code).items())
        and snap["source"] == "yfinance"
        and snap["interval"] == "1d"
        and snap["auto_adjust"] is True,
        "snapshot identity or basis",
    )
    first, last = old[0]["trade_date"], old[OVERLAP - 1]["trade_date"]
    require(snap["start"] <= start.isoformat() and snap["end"] >= last, "snapshot bounds")
    require(
        date.fromisoformat(snap["end"]) < datetime.now(ZoneInfo(MARKETS[code][2])).date(),
        "unclosed or future session",
    )
    rows = [r for r in snap["rows"] if start.isoformat() <= r["trade_date"] <= last]
    for row in rows:
        validate(code, row)
    dates = [r["trade_date"] for r in rows]
    require(dates == sorted(set(dates)), "duplicate or unordered dates")
    overlap = [r for r in rows if r["trade_date"] >= first]
    require(
        [r["trade_date"] for r in overlap] == [r["trade_date"] for r in old[:OVERLAP]],
        "overlap dates differ",
    )
    delta = max(abs(a[k] - b[k]) for a, b in zip(overlap, old, strict=False) for k in OHLC)
    require(math.isfinite(delta) and delta <= 0.01, f"overlap OHLC changed by up to {delta}")
    changes = sum(a["volume"] != b["volume"] for a, b in zip(overlap, old, strict=False))
    prefix = rows[:-OVERLAP]
    report = dict(
        **identity(code),
        source="yfinance",
        start=start.isoformat(),
        old_first=first,
        old_last=old[-1]["trade_date"],
        old_count=len(old),
        old_sha256=digest(old),
        snapshot_sha256=digest(snap),
        overlap=OVERLAP,
        max_price_delta=delta,
        volume_differences=changes,
        count=len(prefix),
        first=dates[0],
        last=prefix[-1]["trade_date"] if prefix else None,
        batch_sha256=digest(prefix),
        missing_volume=sum(r["volume"] is None for r in prefix),
        status="calendar_required",
    )
    if changes > OVERLAP // 10:
        report["status"] = "volume_mismatch"
        return report, prefix
    if sessions:
        require(
            all(sessions[k] == v for k, v in identity(code).items())
            and sessions["reference"]
            and sessions["start"] <= start.isoformat()
            and sessions["end"] >= last,
            "wrong or incomplete calendar",
        )
        expected = [d for d in sessions["dates"] if start.isoformat() <= d <= last]
        require(expected == sorted(set(expected)), "duplicate or unordered sessions")
        missing, extra = sorted(set(expected) - set(dates)), sorted(set(dates) - set(expected))
        report.update(
            calendar=sessions["reference"],
            calendar_sha256=digest(sessions),
            missing_count=len(missing),
            missing=missing[:12],
            extra_count=len(extra),
            extra=extra[:12],
            status="calendar_mismatch",
        )
        # Optional manual review keeps the independent calendar unchanged.
        # List every exception exactly. Never synthesize OHLC, alter the 60
        # overlapping observations or ingest non-session rows in the prefix.
        exceptions = sessions.get("reviewed_discrepancies")
        if exceptions and (missing or extra):
            require(
                exceptions == {"missing": missing, "exclude": extra}, "stale discrepancy review"
            )
            require(len(missing) + len(extra) <= len(expected) / 100, "too many discrepancies")
            require(all(d < first for d in missing + extra), "calendar conflict in overlap")
            excluded = set(extra)
            prefix = [r for r in prefix if r["trade_date"] not in excluded]
            require(prefix, "no valid prefix")
            report.update(
                first=prefix[0]["trade_date"],
                last=prefix[-1]["trade_date"],
                count=len(prefix),
                batch_sha256=digest(prefix),
                missing_volume=sum(r["volume"] is None for r in prefix),
                missing=missing,
                extra=extra,
                partial_calendar=True,
            )
        if (not missing and not extra) or report.get("partial_calendar"):
            report["status"] = "ready" if prefix else "empty"
            if prefix:
                report["plan_sha256"] = digest(report)
    return report, prefix


def apply_plan(db, code, start, snap, sessions, expected):
    """Caller owns transaction. Plain INSERT fails closed on any conflicting key."""
    from app.models.global_index_bar import GlobalIndexDailyBar as Bar
    from app.services.macro.global_index_bar_service import GlobalIndexBarService

    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("LOCK TABLE global_index_daily_bar IN SHARE ROW EXCLUSIVE MODE NOWAIT"))
    old = read_history(db, code)
    report, prefix = plan(code, start, old, snap, sessions)
    if report["status"] == "empty":
        return report
    require(expected and expected == report.get("plan_sha256"), "plan changed or not eligible")
    svc = GlobalIndexBarService(db)
    latest = svc.get_detail(code, limit=2)["latest"]
    for i in range(0, len(prefix), 200):
        db.execute(
            insert(Bar.__table__),
            [{**r, "trade_date": date.fromisoformat(r["trade_date"])} for r in prefix[i : i + 200]],
        )
    new = read_history(db, code)
    size = len(prefix)
    require(new[size:] == old, "existing history changed")
    stamps = {r.pop("fetched_at") for r in new[:size]}
    require(
        len(stamps) == 1 and None not in stamps and digest(new[:size]) == report["batch_sha256"],
        "batch readback differs",
    )
    detail = svc.get_detail(code, limit=10000)
    require(
        len(detail["ohlc"]) == detail["stats"]["count"] == len(new)
        and detail["latest"] == latest
        and detail["stats"]["first_period"] == report["first"],
        "detail readback differs",
    )
    return {**report, "fetched_at": stamps.pop(), "total": len(new)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("code", choices=sorted(MARKETS))
    parser.add_argument("--start", type=date.fromisoformat, default=EARLIEST)
    parser.add_argument("--export-sessions", type=Path)
    parser.add_argument("--sessions", type=Path)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--apply", metavar="PLAN_SHA256")
    args = parser.parse_args()
    code = args.code
    start = max(args.start, floor_date(code))
    today = datetime.now(ZoneInfo(MARKETS[code][2])).date()
    if args.export_sessions:
        require(not args.apply and not args.snapshot and not args.sessions, "export only")
        save(args.export_sessions, calendar_file(code, start, today))
        return
    require(args.snapshot, "choose a new or existing --snapshot file")
    from app.core.database import SessionLocal

    check_registry(code)
    with SessionLocal() as db, db.begin():
        db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout='6s'"))
        old = read_history(db, code)
    end = date.fromisoformat(old[OVERLAP - 1]["trade_date"])
    require(end < today, "overlap includes open session")
    if date.fromisoformat(old[0]["trade_date"]) <= start:
        print(
            json.dumps({"code": code, "status": "already_covered", "first": old[0]["trade_date"]})
        )
        return
    if not args.snapshot.exists():
        require(args.apply is None, "apply requires reviewed snapshot")
        save(args.snapshot, snapshot(code, start, end))
    snap = json.loads(args.snapshot.read_text())
    sessions = json.loads(args.sessions.read_text()) if args.sessions else None
    if args.apply is None:
        report, _ = plan(code, start, old, snap, sessions)
    else:
        with SessionLocal() as db, db.begin():
            db.execute(text("SET LOCAL statement_timeout='10s'"))
            db.execute(text("SET LOCAL lock_timeout='300ms'"))
            report = apply_plan(db, code, start, snap, sessions, args.apply)
        if report["count"]:
            report["status"] = "committed"
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
