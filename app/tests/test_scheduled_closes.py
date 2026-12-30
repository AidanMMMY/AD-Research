"""Publication date alone does not establish market data freshness."""

from datetime import date, datetime

from app.models.etf import ETFInfo, InstrumentDailyBar
from app.services.signal_quality import scheduled_closes, scheduled_universe


def test_christmas_closes_are_market_specific():
    when = datetime.fromisoformat("2026-12-28T09:00:00+08:00")
    assert scheduled_closes(when.date(), when) == {
        "cn_a": date(2026, 12, 25),
        "us": date(2026, 12, 24),
    }


def test_scheduled_ranking_and_single_signals_share_the_same_inputs(db_session):
    when = datetime.fromisoformat("2026-12-30T09:00:00+08:00")
    closes = scheduled_closes(when.date(), when)
    assert closes["us"] == closes["cn_a"] == date(2026, 12, 29)
    instruments = [
        ETFInfo(code=code, market=market, name="sample")
        for code, market in [
            ("LIVE.US", "US"),
            ("ABCD.US", "US"),
            ("000001.SZ", "A股"),
            ("000002.SZ", "A股"),
            ("000003.SZ", "A股"),
            ("EXUSDT", "CRYPTO"),
        ]
    ]
    db_session.add_all(instruments)
    db_session.flush()
    for code, day, close, synthetic in [
        ("LIVE.US", 29, 30, False),
        ("ABCD.US", 28, 10, False),
        ("000001.SZ", 29, 20, True),
        ("000002.SZ", 29, 0, False),
        ("000003.SZ", 29, 10, False),
    ]:
        db_session.add(
            InstrumentDailyBar(
                etf_code=code, trade_date=date(2026, 12, day), close=close, is_synthetic=synthetic
            )
        )
    db_session.flush()
    eligible, excluded = scheduled_universe(db_session, instruments, closes)
    assert [e.code for e in eligible] == ["LIVE.US", "000003.SZ", "EXUSDT"]
    assert excluded == {"us": 1, "cn_a": 2}
