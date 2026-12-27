"""Regression coverage for precision-limited and obsolete crypto daily bars."""

from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest
from sqlalchemy import select

from app.core.exceptions import DataProviderError
from app.data.pipelines.crypto_daily import CryptoDailyPipeline
from app.data.providers.binance_provider import BinanceProvider
from app.models.etf import ETFInfo, InstrumentDailyBar
from app.models.etl import ETLLog

DAY = date(2026, 12, 26)


def _kline(day, close=101):
    ms = int(datetime.combine(day, datetime.min.time(), tzinfo=UTC).timestamp() * 1000)
    return [ms, "100", "105", "98", str(close), "22", ms + 86399999, "301.2"]


def _seed(db, *codes):
    for code in codes:
        db.add(
            ETFInfo(
                code=code,
                name=code,
                market="CRYPTO",
                instrument_type="CRYPTO",
                exchange="BINANCE",
                currency="USDT",
                status="active",
            )
        )
    db.commit()


def _pipeline(db, monkeypatch, samples, day=DAY):
    _seed(db, *samples)
    pipeline = CryptoDailyPipeline(db, target_date=day, seed_instruments=False)
    seen = []

    def get(_path, params):
        code = BinanceProvider.from_binance_symbol(params["symbol"])
        seen.append(code)
        if isinstance(samples[code], Exception):
            raise samples[code]
        return samples[code]

    monkeypatch.setattr(pipeline.provider, "_get", get)
    monkeypatch.setattr("app.data.providers.binance_provider.time.sleep", lambda *_: None)
    return pipeline, seen


def test_partial_delivery_retains_active_denominator_and_explains_gaps(db_session, monkeypatch):
    penny = _kline(DAY)
    penny[3] = "0.000002"
    pipe, seen = _pipeline(
        db_session,
        monkeypatch,
        {
            "BTC.US": [_kline(DAY - timedelta(days=1), 100), _kline(DAY)],
            "MATIC.US": [],
            "BONK.US": [penny],
            "LINK.US": [],
            "APT.US": DataProviderError("do not record upstream text"),
            "SUI.US": [_kline(DAY - timedelta(days=1))],
            "ETH.US": [_kline(DAY), _kline(DAY, 102)],
            "SOL.US": [_kline(DAY, 999)],
        },
    )
    writes = []

    def load(df):
        writes.extend(df.to_dict("records"))
        return len(df)

    monkeypatch.setattr(pipe, "load", load)
    monkeypatch.setattr(
        "app.services.notification_service.NotificationService.send_etl_alert",
        lambda *_, **kw: pytest.fail("partial should not alert"),
    )
    result = pipe.run()
    assert result.success and result.records == 1
    assert "MATIC.US" not in seen and "POL.US" not in seen
    assert writes[0]["etf_code"] == "BTC.US" and writes[0]["pre_close"] == 100
    log = db_session.scalars(select(ETLLog).where(ETLLog.job_name == "crypto_daily_etl")).one()
    assert log.status == "partial"
    assert log.extra_data["expected"] == 8 and log.extra_data["actual"] == 1
    stats = log.extra_data["source_stats"]
    assert stats == {
        "retired_pair": 1,
        "precision": 1,
        "empty_response": 1,
        "request_failed": 1,
        "target_missing": 1,
        "duplicate": 1,
        "invalid_bar": 1,
    }
    assert "upstream text" not in str(log.extra_data)


@pytest.mark.parametrize("field", [1, 2, 3, 4])
def test_any_price_below_storage_floor_isolated(db_session, monkeypatch, field):
    bad = _kline(DAY)
    bad[field] = "0.000002"
    pipe, _ = _pipeline(db_session, monkeypatch, {"PEPE.US": [bad], "BTC.US": [_kline(DAY)]})
    df = pipe.extract()
    assert df.etf_code.tolist() == ["BTC.US"]
    assert df.attrs["source_stats"]["precision"] == 1


@pytest.mark.parametrize(
    ("field", "value"),
    [
        (1, "nan"),
        (4, "inf"),
        (4, "0"),
        (2, "100000000"),
        (3, "-5"),
        (5, "-2"),
        (7, "inf"),
        (7, "1e16"),
    ],
)
def test_out_of_range_bar_does_not_poison_batch(db_session, monkeypatch, field, value):
    bad = _kline(DAY)
    bad[field] = value
    pipe, _ = _pipeline(db_session, monkeypatch, {"BAD.US": [bad], "BTC.US": [_kline(DAY)]})
    df = pipe.extract()
    assert df.etf_code.tolist() == ["BTC.US"]
    assert df.attrs["rejected_bars"] == 1


@pytest.mark.parametrize(
    "previous",
    [
        [],
        [_kline(DAY - timedelta(days=2))],
        [_kline(DAY - timedelta(days=1), 0)],
        [_kline(DAY - timedelta(days=1), 0.00001)],
        [_kline(DAY - timedelta(days=1))] * 2,
    ],
)
def test_no_previous_day_means_no_close_to_close_return(db_session, monkeypatch, previous):
    pipe, _ = _pipeline(db_session, monkeypatch, {"BTC.US": [*previous, _kline(DAY)]})
    row = pipe.extract().iloc[0]
    assert pd.isna(row["pre_close"]) and pd.isna(row["change_pct"])


def test_never_mix_a_foreign_code_or_next_candle(db_session, monkeypatch):
    pipe, _ = _pipeline(
        db_session, monkeypatch, {"BTC.US": [_kline(DAY), _kline(DAY + timedelta(days=1))]}
    )
    df = pipe.provider.fetch_daily_bars(["BTC.US"], DAY, DAY)
    assert df.trade_date.tolist() == [DAY]
    mixed = pd.concat([df, df.assign(etf_code="NOT_REQUESTED.US")])
    monkeypatch.setattr(pipe.provider, "fetch_daily_bars", lambda *_: mixed)
    assert pipe.extract().etf_code.tolist() == ["BTC.US"]


def test_old_matic_history_still_addressable(db_session, monkeypatch):
    day = date(2024, 9, 10)
    pipe, seen = _pipeline(db_session, monkeypatch, {"MATIC.US": [_kline(day)]}, day)
    assert pipe.extract().etf_code.tolist() == ["MATIC.US"]
    assert seen == ["MATIC.US"]


@pytest.mark.parametrize("backend", ["sql", "pandas"])
def test_crypto_indicators_must_not_rewrite_stale_or_zero_bars(db_session, monkeypatch, backend):
    from app.data.indicators import calculator

    _seed(db_session, "BTC.US", "MATIC.US", "PEPE.US", "TEST.US")
    for code, day, px in [
        ("BTC.US", DAY, 100),
        ("MATIC.US", date(2024, 9, 10), 1),
        ("PEPE.US", DAY, 0),
        ("TEST.US", DAY, 200),
    ]:
        db_session.add(
            InstrumentDailyBar(
                etf_code=code,
                trade_date=day,
                close=px,
                open=px,
                low=px,
                high=px,
                is_synthetic=code == "TEST.US",
            )
        )
    db_session.commit()
    submitted = []

    def batch(db, codes, meta, **kw):
        submitted.extend(codes)
        return len(codes)

    def single(db, code, *a, **kw):
        submitted.append(code)
        return []

    monkeypatch.setattr(calculator, "INDICATOR_BACKEND", backend)
    monkeypatch.setattr(calculator, "_batch_calculate_indicators_sql", batch)
    monkeypatch.setattr(calculator, "_calculate_single_code_pandas", single)
    calculator.batch_calculate_indicators(db_session, DAY, market_filter="CRYPTO")
    assert submitted == ["BTC.US"]
    log = db_session.scalars(
        select(ETLLog).where(ETLLog.job_name == "crypto_indicator_calculation")
    ).one()
    assert log.status == "partial"


def test_real_time_is_scoped_and_never_uses_request_time(monkeypatch):
    import json

    from app.api.v1.crypto import _enrich_with_realtime
    from app.schemas.etf import ETFInfoResponse

    instruments = [
        ETFInfoResponse(code=f"{c}.US", name=c, market="CRYPTO")
        for c in ("BTC", "MATIC", "PEPE", "ETH", "SOL", "BAD")
    ]
    stamp = 1700000000000

    def ticker(self, path, params):
        assert "MATICUSDT" not in json.loads(params["symbols"])
        return [
            {
                "symbol": "BTCUSDT",
                "lastPrice": "250.5",
                "priceChangePercent": "0",
                "volume": "0",
                "closeTime": stamp,
            },
            {"symbol": "PEPEUSDT", "lastPrice": "0.0000019"},
            {"symbol": "ETHUSDT", "lastPrice": "NaN"},
            {"symbol": "BADUSDT", "lastPrice": "0"},
            {"symbol": "UNREQUESTEDUSDT", "lastPrice": "999"},
        ]

    monkeypatch.setattr(BinanceProvider, "_get", ticker)
    items = _enrich_with_realtime(instruments)
    assert len(items) == 6
    assert items[0].last_updated == datetime.fromtimestamp(stamp / 1000, UTC)
    assert items[0].price == 250.5 and items[0].volume_24h == items[0].change_pct == 0
    assert items[1].spot_last_day == date(2024, 9, 10)
    assert items[2].price == 0.0000019 and items[2].change_pct is None
    assert all(row.last_updated is None for row in items[1:])
    assert all(row.price is None for row in items[3:])
    for item in items:
        item.model_dump_json()

    def failed(*a, **kw):
        raise DataProviderError("offline")

    monkeypatch.setattr(BinanceProvider, "_get", failed)
    assert all(
        row.last_updated is None and row.price is None for row in _enrich_with_realtime(instruments)
    )


def test_zero_prices_hidden_in_market_history_and_snapshot_without_deleting(db_session):
    from app.services.market_data_service import MarketDataService

    _seed(db_session, "MATIC.US", "PEPE.US", "BTC.US")
    for code, d, px in [
        ("PEPE.US", DAY, 0),
        ("BTC.US", DAY, 100),
        ("MATIC.US", date(2024, 9, 10), 0.35),
    ]:
        db_session.add(
            InstrumentDailyBar(etf_code=code, trade_date=d, open=px, high=px, low=px, close=px)
        )
    db_session.commit()
    svc = MarketDataService(db_session)
    pepe = svc.get_history("PEPE.US", adjusted=True)
    assert not pepe.items and pepe.excluded_prices == 1
    old = svc.get_history("MATIC.US")
    assert old.spot_last_day == date(2024, 9, 10) and len(old.items) == 1
    assert [r.etf_code for r in svc.get_snapshot(["MATIC.US", "PEPE.US", "BTC.US"]).items] == [
        "BTC.US"
    ]
    assert db_session.query(InstrumentDailyBar).count() == 3


def test_crypto_schedule_uses_last_closed_utc_date(monkeypatch):
    from contextlib import nullcontext

    from app.core import scheduler

    sent = []
    monkeypatch.setattr(scheduler, "redis_lock", lambda *a, **kw: nullcontext(True))
    monkeypatch.setattr(scheduler.calculate_indicators, "delay", lambda **kw: sent.append(kw))
    scheduler.run_crypto_indicator_calculation()
    scheduler.run_crypto_indicator_calculation(DAY)
    assert sent[0]["target_date"] == (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
    assert sent[1]["target_date"] == DAY.isoformat()
    assert all(x["market_filter"] == "CRYPTO" for x in sent)
