"""No real market calls. Exercise the scheduled parent and the isolated collector."""

import json
import subprocess
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest
import requests

from app.data.pipelines import futures_fetch, holdings_fetch
from app.data.pipelines.etf_holdings import ETFHoldingsPipeline
from app.data.pipelines.futures import FuturesContractDiscoveryPipeline
from app.models.etf import ETFHoldingFailed, ETFInfo
from app.models.futures import FuturesContract


def holding(code="510300.SH"):
    return pd.DataFrame(
        [
            {
                "etf_code": code,
                "holding_code": "000001",
                "source": "eastmoney_f10",
                "snapshot_date": date(2026, 9, 30),
                "weight": 0.012345,
                "shares": None,
            }
        ]
    )


def test_holdings_timeout_does_not_penalize_unvisited_or_retry(db_session):
    db_session.add_all(
        [
            ETFInfo(code=c, name=c, market="A股", instrument_type="ETF")
            for c in ("510300.SH", "510500.SH")
        ]
    )
    db_session.commit()

    def stuck(args, **kw):
        assert not db_session.in_transaction()
        root = Path(args[3])
        holdings_fetch._save(root, "eastmoney_f10", [holding()])
        holdings_fetch._save(root, "tushare", [])
        holdings_fetch._save(root, "cninfo", [])
        (root / "akshare.part").write_text("[")
        raise subprocess.TimeoutExpired(args, kw["timeout"])

    job = ETFHoldingsPipeline(db_session, bounded_fetch=True)
    with patch.object(holdings_fetch.subprocess, "run", side_effect=stuck) as launch:
        result = job.run_with_retry(2)
    assert launch.call_count == 1
    assert result.success and result.records == 1 and job._log.status == "partial"
    assert job._log.extra_data["unfinished_stage"] == "akshare"
    assert job._log.extra_data["fetch"] == "deadline"
    assert db_session.query(ETFHoldingFailed).count() == 0


def test_holdings_source_contract(tmp_path, monkeypatch):
    (tmp_path / "codes").write_text(json.dumps(["510300.SH"]))
    previous = requests.Session.request

    def stock(code):
        assert requests.Session.request is not previous
        return holding(code)

    monkeypatch.setattr("app.data.providers.eastmoney_f10_provider.fetch_etf_holdings", stock)
    holdings_fetch._main(str(tmp_path))
    assert requests.Session.request is previous
    assert all((tmp_path / s).exists() for s in holdings_fetch.STAGES)
    assert json.loads((tmp_path / "eastmoney_f10").read_text()) == [
        {
            "etf_code": "510300.SH",
            "holding_code": "000001",
            "weight": 0.012345,
            "source": "eastmoney_f10",
            "shares": None,
            "snapshot_date": "2026-09-30",
        }
    ]


def test_holdings_child_isolated_no_targets():
    before = requests.Session.request
    frame, info = holdings_fetch.fetch([])
    assert requests.Session.request is before
    assert frame.empty and info["fetch"] == "finished"
    assert info["stage_rows"] == dict.fromkeys(holdings_fetch.STAGES, 0)


def test_unrequested_fund_is_rejected():
    def wrong(args, **kw):
        holdings_fetch._save(Path(args[3]), "eastmoney_f10", [holding("OTHER")])

    with (
        patch.object(holdings_fetch.subprocess, "run", side_effect=wrong),
        pytest.raises(ValueError),
    ):
        holdings_fetch.fetch(["510300.SH"])


@pytest.mark.parametrize("cls", [ETFHoldingsPipeline, FuturesContractDiscoveryPipeline])
def test_empty_timeout_is_failed_once(db_session, cls):
    with patch("subprocess.run", side_effect=subprocess.TimeoutExpired(["test"], 10)) as launch:
        job = cls(db_session, bounded_fetch=True)
        result = job.run_with_retry(2)
    assert launch.call_count == 1 and not result.success and result.defer_retry
    assert job._log.status == "failed"
    assert job._log.extra_data["fetch"] == "deadline"


def test_monthly_partial_preserves_dce_and_skips_guesses(db_session):
    db_session.add(
        FuturesContract(
            code="M0",
            name="豆粕",
            exchange="DCE",
            product="农产品",
            underlying_instrument="M2705",
            is_main=True,
        )
    )
    db_session.commit()

    def stuck(args, **kw):
        assert not db_session.in_transaction()
        root = Path(args[3])
        for exchange, symbol, variety in (("SHFE", "CU2703", "CU"), ("DCE", "M0", "M")):
            frame = pd.DataFrame(
                [
                    {
                        "date": args[5],
                        "symbol": symbol,
                        "variety": variety,
                        "open_interest": 10,
                        "close": 20,
                        "open": 18,
                        "high": 21,
                        "low": 17,
                    }
                ]
            )
            futures_fetch._save(root, exchange, frame)
        raise subprocess.TimeoutExpired(args, kw["timeout"])

    with (
        patch.object(futures_fetch.subprocess, "run", side_effect=stuck) as launch,
        patch("app.data.pipelines.futures._dce_specific_lookup") as probe,
    ):
        job = FuturesContractDiscoveryPipeline(db_session, bounded_fetch=True)
        result = job.run_with_retry(2)
    probe.assert_not_called()
    assert launch.call_count == 1 and result.records == 1 and result.quality == "partial"
    assert job._log.extra_data["unresolved_continuous"] == 1
    assert {r.code: r.underlying_instrument for r in db_session.query(FuturesContract)} == {
        "M0": "M2705",
        "CU0": "CU2703",
    }


@pytest.mark.parametrize("discovery", [True, False])
def test_manual_futures_refresh_uses_same_limits(discovery):
    from app.api.v1 import futures as api
    from app.data.pipelines.base import ETLResult

    with (
        patch.object(api, "redis_lock") as lock,
        patch.object(api, "SessionLocal") as create,
        patch.object(api, "FuturesContractDiscoveryPipeline") as directory,
        patch.object(api, "FuturesDailyPipeline") as daily,
    ):
        lock.return_value.__enter__.return_value = True
        directory.return_value.run_with_retry.return_value = ETLResult(
            success=True, records=4, quality="partial"
        )
        daily.return_value.run_with_retry.return_value = ETLResult(success=True, records=7)
        result = api.refresh_futures(None, discovery)
        if discovery:
            directory.assert_called_once_with(create.return_value, bounded_fetch=True)
        else:
            directory.assert_not_called()
        daily.assert_called_once_with(create.return_value, bounded_fetch=True)
        assert result["status"] == ("partial" if discovery else "ok")
        create.return_value.close.assert_called_once()
