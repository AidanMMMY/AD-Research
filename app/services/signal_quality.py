"""Read-time signal visibility and price evidence checks."""

from collections import defaultdict
from collections.abc import Iterable
from datetime import date

from sqlalchemy import or_, select, tuple_
from sqlalchemy.orm import Session

from app.models.etf import ETFInfo, InstrumentDailyBar
from app.models.etl import Signal
from app.services.backtest_market import instrument_profile


def visible_signal_scope(user_id: int | None):
    """Without an owner context, only system-published signals are visible."""
    shared = Signal.user_id.is_(None)
    return shared if user_id is None else or_(shared, Signal.user_id == user_id)


def invalid_crypto_signal_ids(
    db: Session, rows: Iterable[tuple[Signal, ETFInfo | None]]
) -> set[int]:
    """Check the strategy's as-of bar, not its later publication date.

    Look up only anchors from the requested page by composite primary key.
    A global anti-join would inspect millions of unrelated signal records.
    'stale' alone also matches valid prior UTC closes. Missing evidence is
    not proof that an existing historical record has a bad price.
    """
    anchors: dict[tuple[str, date], list[int]] = defaultdict(list)
    for signal, info in rows:
        if instrument_profile(signal.etf_code, info)[0] != "crypto":
            continue
        data = signal.extra_data
        value = data.get("as_of_date") if isinstance(data, dict) else None
        if not isinstance(value, str):
            continue
        try:
            day = date.fromisoformat(value)
        except ValueError:
            continue
        anchors[signal.etf_code, day].append(signal.id)

    bar = InstrumentDailyBar
    prices = (bar.open, bar.high, bar.low, bar.close)
    keys = list(anchors)
    invalid: set[int] = set()
    for start in range(0, len(keys), 300):
        stmt = select(bar.etf_code, bar.trade_date).where(
            tuple_(bar.etf_code, bar.trade_date).in_(keys[start : start + 300]),
            or_(
                bar.is_synthetic,
                *(price.is_(None) for price in prices),
                bar.low <= 0,
                bar.low > bar.open,
                bar.low > bar.close,
                bar.high < bar.open,
                bar.high < bar.close,
            ),
        )
        for code, day in db.execute(stmt):
            invalid.update(anchors[code, day])
    return invalid
