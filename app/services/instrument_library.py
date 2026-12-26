"""Indexed daily bars for the instrument browser. No per-row HTTP requests."""

from collections import defaultdict

from sqlalchemy import Float, case, cast, func, select, true
from sqlalchemy.orm import Session

from app.core.us_calendar import session_date, valid_bar
from app.models.etf import ETFInfo, InstrumentDailyBar, StockFundamental

Bar = InstrumentDailyBar


def size_expression():
    """Match the A-share market cap enrichment in ETFService._to_response."""
    mv = (
        select(StockFundamental.total_mv)
        .where(StockFundamental.stock_code == ETFInfo.code)
        .order_by(StockFundamental.trade_date.desc())
        .limit(1)
        .correlate(ETFInfo)
        .scalar_subquery()
    )
    return case(
        (
            (ETFInfo.instrument_type == "STOCK") & (ETFInfo.market == "A股"),
            func.coalesce(mv * 10000, ETFInfo.market_cap, ETFInfo.fund_size),
        ),
        else_=func.coalesce(ETFInfo.market_cap, ETFInfo.fund_size),
    )


def _bars(*columns):
    return (
        select(*columns)
        .where(
            Bar.etf_code == ETFInfo.code,
            Bar.is_synthetic.is_(False),
            ETFInfo.market.is_distinct_from("US") | session_date(Bar.trade_date),
        )
        .order_by(Bar.trade_date.desc())
        .correlate(ETFInfo)
    )


def ordered(query, sort: str):
    """Sort before pagination. Unsorted lists prefer active instruments."""
    name = sort.removeprefix("-")
    if name == "code":
        return query.order_by(ETFInfo.code.desc() if sort.startswith("-") else ETFInfo.code)
    if name == "size":
        column = size_expression()
    elif name == "date":
        column = _bars(Bar.trade_date).limit(1).scalar_subquery()
    elif name == "close":
        column = _bars(Bar.close).limit(1).scalar_subquery()
    elif name == "change":
        # Some providers only store closes. Use the two adjacent unadjusted
        # daily bars for the fallback, identical to the displayed metric.
        current = _bars(Bar.close).limit(1).scalar_subquery()
        previous = _bars(Bar.close).offset(1).limit(1).scalar_subquery()
        column = func.coalesce(
            _bars(Bar.change_pct).limit(1).scalar_subquery(),
            (cast(current, Float) / func.nullif(previous, 0) - 1) * 100,
        )
    else:
        return query.order_by(case((ETFInfo.status == "active", 0), else_=1), ETFInfo.code)
    order = column.desc() if sort.startswith("-") else column.asc()
    return query.order_by(order.nulls_last(), ETFInfo.code)


def attach_bars(db: Session, items) -> None:
    """Bound reads to 30 real bars per displayed code on PostgreSQL."""
    if not items:
        return
    codes = [item.code for item in items]
    fields = (Bar.trade_date, Bar.close, Bar.change_pct)
    if db.get_bind().dialect.name == "postgresql":
        bars = _bars(*fields).limit(30).lateral()
        stmt = (
            select(ETFInfo.code, bars.c.trade_date, bars.c.close, bars.c.change_pct)
            .select_from(ETFInfo)
            .join(bars, true())
            .where(ETFInfo.code.in_(codes))
            .order_by(ETFInfo.code, bars.c.trade_date.desc())
        )
    else:
        rank = func.row_number().over(partition_by=Bar.etf_code, order_by=Bar.trade_date.desc())
        recent = (
            select(Bar.etf_code, *fields, rank.label("rn"))
            .where(Bar.etf_code.in_(codes), Bar.is_synthetic.is_(False), valid_bar(Bar))
            .subquery()
        )
        stmt = (
            select(recent.c.etf_code, recent.c.trade_date, recent.c.close, recent.c.change_pct)
            .where(recent.c.rn <= 30)
            .order_by(recent.c.etf_code, recent.c.rn)
        )
    grouped = defaultdict(list)
    for code, day, price, pct in db.execute(stmt):
        grouped[code].append((day, price, pct))
    for item in items:
        rows = grouped[item.code]
        if not rows:
            continue
        day, close, pct = rows[0]
        item.quote_date = day
        item.close = float(close) if close is not None else None
        item.trend = [float(r[1]) for r in reversed(rows) if r[1] is not None]
        if pct is not None:
            item.change_pct = float(pct)
        elif close is not None and len(rows) > 1 and rows[1][1]:
            item.change_pct = float((close / rows[1][1] - 1) * 100)
            item.change_from = rows[1][0]
