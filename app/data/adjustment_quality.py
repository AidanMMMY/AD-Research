"""Quarantine suspect *joins* between factor bases, never infer a replacement factor."""

from datetime import date
from itertools import chain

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
    if not 0.5 <= raw * ratio <= 2:
        if 0.8 <= raw <= 1.2:
            return True
        # A real split normally moves the raw price and factor in opposite
        # directions. Treat a near-duplicate move as suspect, never invert it.
        if (raw - 1) * (ratio - 1) > 0 and abs(ratio - 1) > 0.15 and 0.8 <= raw / ratio <= 1.2:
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


def mixed_basis_atr(code: str, day: date) -> bool:
    """Frozen 2026-12-31 replay. Retire only after a verified same-basis rebuild."""
    return code == "600519.SH" and (
        date(2026, 4, 1) <= day <= date(2026, 11, 8) or day == date(2026, 11, 24)
    )


def _check_persisted_range(code, first, last):
    """A corrected price does not retroactively repair persisted rolling metrics."""
    # Last 299 observed quotes after the right repair boundary, inclusive.
    # Retain this independent hold until old indicator rows are revalidated.
    if code in {"600026.SH", "000001.SZ"}:
        start, end = date(2022, 10, 24), date(2026, 4, 1)
        if first <= end and last >= start:
            error = AdjustmentDiscontinuity(code, start, end)
            error.detail.update(
                code="indicator_history_quarantined",
                message=f"{code} 在 {start} 至 {end} 的历史指标涉及复权异常，暂不展示。可查看不复权行情。",
            )
            raise error
    if code != "600519.SH":
        return
    # Frozen audit windows, independent of the now-repaired bar factors.
    # Last 300-session warmup crossing the second seam ends March 31.
    # Nov 24 returns agree but mixed-basis ATR is handled separately at serialization.
    for start, end, reason in (
        (date(2022, 10, 24), date(2026, 3, 31), "历史复权因子已修复，旧指标尚待重核"),
        (date(2026, 11, 9), date(2026, 11, 23), "历史指标与现有行情复算有差异"),
        (date(2026, 11, 25), date(2026, 12, 28), "补入行情后旧指标窗口不完整"),
    ):
        if first <= end and last >= start:
            error = AdjustmentDiscontinuity(code, start, end)
            error.detail.update(
                code="indicator_history_quarantined",
                message=f"{code} 在 {start} 至 {end}，{reason}，暂不展示。",
            )
            raise error


def _check_indicator_bars(rows):
    try:
        check_bars(rows)
    except AdjustmentDiscontinuity as error:
        error.detail.update(
            code="indicator_history_quarantined",
            message="该区间或指标预热期的复权因子待核，暂不展示受影响的指标。",
        )
        raise


def check_indicator_history(db, code, first, last):
    if not code.endswith((".SH", ".SZ", ".BJ", ".US")):
        return
    _check_persisted_range(code, first, last)
    from sqlalchemy import select

    from app.models.etf import InstrumentDailyBar as Bar

    # Cold single-instrument reads only. Use the same observations as the
    # 300-session default lookback, including suspensions and post-split gaps.
    stmt = select(Bar.etf_code, Bar.trade_date, Bar.close, Bar.pre_close, Bar.adj_factor).where(
        Bar.etf_code == code
    )
    prior = db.execute(
        stmt.where(Bar.trade_date < first).order_by(Bar.trade_date.desc()).limit(299)
    ).all()
    selected = db.execute(stmt.where(Bar.trade_date.between(first, last)).order_by(Bar.trade_date))

    with selected:
        _check_indicator_bars(chain(reversed(prior), selected))


def check_latest_batch(db, indicators):
    """Keep each instrument's actual as-of and index limit, even in a mixed batch."""
    from sqlalchemy import select, union_all

    from app.models.etf import InstrumentDailyBar as Bar

    stmt = select(Bar.etf_code, Bar.trade_date, Bar.close, Bar.pre_close, Bar.adj_factor)
    for offset in range(0, len(indicators), 32):
        windows = []
        for row in indicators[offset : offset + 32]:
            code, day = row.etf_code, row.trade_date
            if not code.endswith((".SH", ".SZ", ".BJ", ".US")):
                continue
            _check_persisted_range(code, day, day)
            prices = (
                stmt.where(Bar.etf_code == code, Bar.trade_date <= day)
                .order_by(Bar.trade_date.desc())
                .limit(300)
                .subquery()
            )
            windows.append(select(prices))
        if windows:
            # Fetch at most 32 x 300 rows, not the whole price table or one trip per code.
            query = union_all(*windows).order_by("etf_code", "trade_date")
            with db.execute(query) as result:
                _check_indicator_bars(result)
