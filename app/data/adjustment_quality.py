"""Quarantine suspect *joins* between factor bases, never infer a replacement factor."""

from datetime import date

SEAMS = (date(2022, 10, 25), date(2025, 1, 2))


class AdjustmentDiscontinuity(ValueError):
    def __init__(self, code, before, after):
        self.detail = {
            "code": "adjustment_discontinuity",
            "symbol": code,
            "start": str(before),
            "end": str(after),
            "message": f"{code} 在 {before} 至 {after} 的复权因子衔接待核，暂不计算跨段收益。可查看不复权行情。",
        }
        super().__init__(self.detail["message"])


def suspect(code, before, after, previous, current, f0, f1, pre_close=None):
    """A split with a compensating price change is not a basis reset.

    A-share pre_close is the ex-rights reference. Do not assume that US
    pre_close has the same meaning. A 10bp tolerance accommodates rounding
    of historical factor vintages, but never converts one vintage to another.
    """
    if not (previous and current and f0 and f1) or f0 == f1:
        return False
    previous, current, f0, f1 = map(float, (previous, current, f0, f1))
    if min(previous, current, f0, f1) <= 0:
        return False
    raw, ratio = current / previous, f1 / f0
    if 0.8 <= raw <= 1.2 and not 0.5 <= raw * ratio <= 2:
        return True
    if not code.endswith((".SH", ".SZ", ".BJ")) or abs(ratio - 1) <= 0.001:
        return False
    if not any(before < boundary <= after for boundary in SEAMS):
        return False
    if pre_close and float(pre_close) > 0:
        return abs(float(pre_close) * ratio / previous - 1) > 0.001
    return not 0.8 <= raw * ratio <= 1.2 or 0.8 <= raw <= 1.2


def check_bars(bars):
    """Bars must be ascending within each symbol. Never compare two issuers."""
    last = {}
    for bar in bars:
        code = bar.etf_code
        prev = last.get(code)
        if prev is not None and suspect(
            code,
            prev.trade_date,
            bar.trade_date,
            prev.close,
            bar.close,
            prev.adj_factor,
            bar.adj_factor,
            getattr(bar, "pre_close", None),
        ):
            raise AdjustmentDiscontinuity(code, prev.trade_date, bar.trade_date)
        last[code] = bar


def check_indicator_history(db, code, first, last):
    """A corrected price does not retroactively repair persisted rolling metrics."""
    if not code.endswith((".SH", ".SZ", ".BJ")) or last < SEAMS[0]:
        return
    if code == "600519.SH" and first < date(2026, 4, 1):
        # Last 300-session warmup crossing the second seam ends March 31.
        # Release only after independently validating replacement indicators.
        error = AdjustmentDiscontinuity(code, SEAMS[0], date(2026, 3, 31))
        error.detail.update(
            code="indicator_history_quarantined",
            message="该区间历史指标受旧复权基准影响，尚未完成独立复核。",
        )
        raise error
    from sqlalchemy import select

    from app.models.etf import InstrumentDailyBar as Bar

    # Two small index probes per boundary, only on historical read misses.
    stmt = select(Bar.etf_code, Bar.trade_date, Bar.close, Bar.pre_close, Bar.adj_factor).where(
        Bar.etf_code == code
    )
    for boundary in SEAMS:
        if boundary > last:
            continue
        prev = db.execute(
            stmt.where(Bar.trade_date < boundary).order_by(Bar.trade_date.desc()).limit(1)
        ).first()
        if prev is None:
            continue
        current = db.execute(
            stmt.where(Bar.trade_date.between(boundary, last)).order_by(Bar.trade_date).limit(1)
        ).first()
        if current is None:
            continue
        if first >= boundary and db.scalar(
            select(Bar.trade_date)
            .where(Bar.etf_code == code, Bar.trade_date.between(boundary, first))
            .order_by(Bar.trade_date)
            .offset(299)
            .limit(1)
        ):
            continue
        try:
            check_bars([prev, current])
        except AdjustmentDiscontinuity as error:
            error.detail.update(
                code="indicator_history_quarantined",
                message="该历史区间的复权因子衔接待核，暂不展示可能受影响的指标。",
            )
            raise
