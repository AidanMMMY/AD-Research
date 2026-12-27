"""Price evidence required by public indicator and score paths."""

from datetime import UTC, datetime

from sqlalchemy import and_, case, or_, select, true
from sqlalchemy.orm import Session

from app.data.crypto_quality import LAST_SPOT_DAY, valid_stored_bar
from app.models.etf import ETFIndicator, ETFInfo, InstrumentDailyBar
from app.models.scoring import ETFScore


def _verified_indicator(*, latest: bool):
    """Match the exact closed candle. A valid anchor cannot prove the entire lookback."""
    ind = ETFIndicator
    bar = InstrumentDailyBar
    today = datetime.now(UTC).date()
    valid_anchor = (
        select(1)
        .select_from(bar)
        .where(
            bar.etf_code == ind.etf_code,
            bar.trade_date == ind.trade_date,
            valid_stored_bar(bar),
        )
        .correlate(ind)
        .exists()
    )
    return and_(
        ind.trade_date < today,
        valid_anchor,
        # Missing warm-up averages are normal. Zero RSI is also legitimate.
        *(or_(ma.is_(None), ma > 0) for ma in (ind.ma5, ind.ma10, ind.ma20, ind.ma60)),
        *(
            (
                ind.etf_code != code
                if latest and today > last_day
                else or_(ind.etf_code != code, ind.trade_date <= last_day)
            )
            for code, last_day in LAST_SPOT_DAY.items()
        ),
    )


def eligible_indicator(*, latest: bool):
    """Use with ETFInfo joined. Keep other markets' calendars and evidence rules."""
    crypto = or_(ETFInfo.market == "CRYPTO", ETFInfo.instrument_type == "CRYPTO")
    return case((crypto, _verified_indicator(latest=latest)), else_=true())


def score_has_evidence(db: Session, score: ETFScore, info: ETFInfo, *, latest: bool) -> bool:
    """Validate after selecting the score so invalid dates cannot roll backwards."""
    if info.market != "CRYPTO" and info.instrument_type != "CRYPTO":
        return True
    return (
        db.scalar(
            select(ETFIndicator.id)
            .where(
                ETFIndicator.etf_code == score.etf_code,
                ETFIndicator.trade_date == score.trade_date,
                _verified_indicator(latest=latest),
            )
            .limit(1)
        )
        is not None
    )
