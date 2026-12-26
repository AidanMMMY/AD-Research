"""Provider boundaries, with no provider credentials, downloads or live positions."""

from datetime import date
from types import SimpleNamespace

import pandas as pd
import pytest

from app.data.pipelines.etf_holdings import ETFHoldingsPipeline
from app.data.providers.tushare_provider import TushareProvider
from app.models.etf import ETFHoldingUnavailable, ETFInfo

DAY = date(2026, 6, 30)


def _batch(codes):
    return pd.DataFrame(
        [
            {
                "ts_code": code,
                "symbol": "600519.SH",
                "end_date": "20260630",
                "mkv": 800,
                "amount": 10,
                "stk_mkv_ratio": weight,
            }
            for code, weight in codes
        ]
    )


def test_bulk_whitelist_is_an_output_boundary(monkeypatch):
    provider = object.__new__(TushareProvider)
    calls = []

    def fetch(**kwargs):
        calls.append(kwargs)
        return _batch([("A", 12), ("B", 0.4), ("C.OF", 6)])

    monkeypatch.setattr(provider, "_fetch_fund_portfolio_period", fetch)
    assert provider.fetch_etf_holdings_batch([]) == ({}, [])
    assert calls == []
    result, missing = provider.fetch_etf_holdings_batch(["B", "D"], period="20260630")
    assert list(result) == ["B"] and missing == ["D"]
    # Filtering must not change unit detection or lead to a second bulk pull.
    assert result["B"].iloc[0]["weight"] == pytest.approx(0.004)
    assert len(calls) == 1
    result, missing = provider.fetch_etf_holdings_batch(None, period="20260630")
    assert sorted(result) == ["A", "B", "C.OF"] and missing == []


def _fund(code, day=DAY):
    return pd.DataFrame(
        [{"etf_code": code, "holding_code": "X", "holdings_as_of_date": day, "weight": 0.1}]
    )


@pytest.mark.parametrize("day", [DAY, date(2026, 3, 31)])
def test_bulk_does_not_reenter_primary_or_unavailable_baskets(db_session, monkeypatch, day):
    pipe = ETFHoldingsPipeline(db_session)
    db_session.add_all(
        ETFInfo(code=c, name=c, market="A股", instrument_type="ETF")
        for c in ("A", "B", "C", "stale")
    )
    db_session.add(ETFHoldingUnavailable(etf_code="C", category="货币型", reason="fixture"))
    db_session.commit()
    calls = []

    def batch(ts_codes, period):
        calls.append((set(ts_codes), period))
        # Simulate a provider ignoring its whitelist, including bogus missing codes.
        return {**{k: _fund(k) for k in ["A", "B", "C", "other"]}, "stale": _fund("stale", day)}, [
            "A",
            "other",
        ]

    stub = SimpleNamespace(
        _latest_disclosed_period=lambda: "20260630", fetch_etf_holdings_batch=batch
    )
    monkeypatch.setattr("app.data.pipelines.etf_holdings.TushareProvider", lambda: stub)
    monkeypatch.setattr(
        pipe,
        "_fetch_eastmoney",
        lambda _: {
            "A": _fund("A"),
            "stale": _fund("stale", date(2026, 3, 31)),
        },
    )
    monkeypatch.setattr(pipe, "_fetch_cninfo_pdf", lambda *_: pytest.fail("unexpected fallback"))
    df = pipe.extract()
    assert calls == [({"B", "stale"}, "20260630")]
    assert set(df.etf_code) == {"A", "B", "stale"}
    assert df[df.etf_code == "A"].source.tolist() == ["eastmoney_f10"]
    assert df[df.etf_code == "B"].source.tolist() == ["tushare"]
    assert not df.duplicated(["etf_code", "snapshot_date"]).any()
    assert len(df) == (4 if day == DAY else 3)


def test_coverage_audit_separates_total_eligible_and_comparable(db_session):
    from app.models.etf import ETFHolding
    from scripts.audit_etf_holdings import audit

    db_session.add_all(
        ETFInfo(code=c, name=c, market="A股", instrument_type="ETF")
        for c in ("A", "B", "C", "empty")
    )
    db_session.add(ETFHoldingUnavailable(etf_code="C", category="货币型", reason="fixture"))
    db_session.flush()
    for code in ("A", "B", "C"):
        for stamp in (DAY, date(2026, 3, 31)):
            for i in range(10):
                provider = "tushare" if code == "B" and i == 0 else "eastmoney_f10"
                db_session.add(
                    ETFHolding(
                        etf_code=code,
                        holding_code=f"row{i}",
                        holdings_as_of_date=stamp,
                        snapshot_date=stamp,
                        weight=0.01,
                        source=provider,
                    )
                )
    db_session.flush()
    out = audit(db_session, DAY)
    assert out["eligible"] == 3 and out["no_dated_snapshot"] == 1
    assert out["all_stored"] == {"funds": 3, "rows": 60, "periods": 6, "clean_periods": 4}
    assert out["eligible_latest"] == {
        "with_date": 2,
        "clean": 1,
        "nav_candidate": 1,
        "two_dates": 2,
        "comparable": 1,
    }
    assert out["latest_sources"] == {"eastmoney_f10": 1, "mixed": 1}
    assert out["latest_pair_issues_nonexclusive"] == {"mixed_sources": 1}
