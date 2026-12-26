from datetime import date

import pytest

from app.models.etf import ETFHolding, ETFInfo
from app.schemas.etf import ETFHoldingDiffResponse, ETFHoldingResponse, ETFHoldingSnapshotItem
from app.services.etf_service import ETFService

EARLY = date(2026, 6, 30)
LATE = date(2026, 9, 30)
CODES = ["BRK.A", "BRK.B", "300750", *(f"US{i}" for i in range(7))]


@pytest.fixture
def fund(db_session):
    db_session.add(ETFInfo(code="Fund", name="Fund"))
    db_session.flush()
    return ETFService(db_session)


def seed(service, day, codes=CODES, source="eastmoney_f10", weight=0.01, identity=None):
    for code in codes:
        service.db.add(
            ETFHolding(
                etf_code="Fund",
                holding_code=code,
                holdings_as_of_date=day,
                snapshot_date=identity or day,
                source=source,
                weight=weight,
            )
        )
    service.db.commit()


def test_raw_mixed_period_kept_but_not_used_for_membership(fund):
    seed(fund, EARLY)
    seed(fund, LATE)
    seed(fund, LATE, ["300750.SZ", *(f"extra{i}" for i in range(12))], "tushare")
    latest = ETFHoldingResponse(**fund.get_holdings("Fund"))
    assert latest == ETFHoldingResponse(**fund.get_holdings_by_date("Fund", LATE))
    assert len(latest.holdings) == 23
    assert latest.source is None and latest.source_counts == {"eastmoney_f10": 10, "tushare": 13}
    assert {h.source for h in latest.holdings} == {"eastmoney_f10", "tushare"}
    snapshot = ETFHoldingSnapshotItem(**fund.list_holdings_snapshots("Fund")[0])
    assert snapshot.quality_issues == latest.quality_issues
    assert set(snapshot.quality_issues) == {"mixed_sources", "over_ten", "ambiguous_codes"}
    assert snapshot.total_weight is None and latest.total_weight is None
    diff = ETFHoldingDiffResponse(**fund.diff_holdings("Fund", EARLY, LATE))
    assert diff.quality_issues == latest.quality_issues and not diff.entries
    assert diff.total_weight_change is None


def test_clean_snapshot_share_classes_and_known_zero(fund):
    seed(fund, EARLY)
    seed(fund, LATE, [*CODES[:-1], "NEW"], weight=0)
    latest = fund.get_holdings("Fund")
    assert latest["quality_issues"] == [] and latest["total_weight"] == 0
    assert {"BRK.A", "BRK.B"} <= {r["holding_code"] for r in latest["holdings"]}
    diff = fund.diff_holdings("Fund", EARLY, LATE)
    assert not diff["quality_issues"]
    assert diff["added_count"] == diff["removed_count"] == 1
    assert diff["decreased_count"] == 9
    assert diff["total_weight_change"] == pytest.approx(-0.1)


@pytest.mark.parametrize(
    ("issue", "kwargs"),
    [
        ("mixed_sources", {"codes": CODES[:1], "source": "other"}),
        ("ambiguous_codes", {"codes": [*CODES[:-1], "300750.SZ"]}),
        ("invalid_weight", {"weight": -0.01}),
        ("missing_weight", {"weight": None}),
        ("excess_weight", {"weight": 0.12}),
        ("date_conflict", {"identity": EARLY}),
        ("undated", {}),
    ],
)
def test_unsafe_period_does_not_get_subtotal(fund, issue, kwargs):
    if issue == "mixed_sources":
        seed(fund, LATE, CODES[1:])
    seed(fund, None if issue == "undated" else LATE, **kwargs)
    latest = fund.get_holdings("Fund")
    assert issue in latest["quality_issues"]
    assert latest["total_weight"] is None


@pytest.mark.parametrize(
    ("issue", "kwargs"),
    [
        ("missing_period", {"codes": []}),
        ("under_ten", {"codes": CODES[1:]}),
        ("source_change", {"source": "tushare"}),
        ("ambiguous_codes", {"codes": [*CODES[:2], "300750.SZ", *CODES[3:]]}),
    ],
)
def test_do_not_infer_trades(fund, issue, kwargs):
    seed(fund, EARLY)
    seed(fund, LATE, **kwargs)
    diff = fund.diff_holdings("Fund", EARLY, LATE)
    assert issue in diff["quality_issues"]
    assert not diff["entries"] and diff["total_weight_change"] is None
    reverse = fund.diff_holdings("Fund", LATE, EARLY)
    assert "invalid_order" in reverse["quality_issues"] and not reverse["entries"]
