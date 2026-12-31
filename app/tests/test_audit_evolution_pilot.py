from datetime import date, datetime
from types import SimpleNamespace

import pytest

from scripts.audit_evolution_pilot import DEC, EXHIBITS, research_edges, revisions

CODE = "000932.SZ"
ASOF = date(2026, 9, 22)


def filing(ann, title, day, **kwargs):
    stamp = datetime.fromisoformat(day)
    return SimpleNamespace(
        **(
            {
                "ts_code": CODE,
                "stock_code": CODE[:6],
                "name": "华菱钢铁",
                "sec_code": CODE[:6],
                "announcement_id": ann,
                "source": "cninfo",
                "announcement_title": title,
                "is_periodic": True,
                "adjunct_type": "semi",
                "fiscal_year": 2025,
                "announcement_time": stamp,
                "adjunct_url": f"finalpage/{day}/{ann}.PDF",
                "created_at": stamp,
                "updated_at": stamp,
                "extracted_at": None,
                "extraction_status": "pending",
            }
            | kwargs
        )
    )


def test_paired_revision_only_when_known_and_not_price_or_earnings_evidence():
    orig = filing("1225492165", "2026年半年度报告", "2026-08-22")
    rev = filing(
        "1225561731",
        "2026年半年度报告（更正后）",
        "2026-09-12",
        created_at=datetime(2026, 9, 14),
        updated_at=datetime(2026, 9, 19),
    )
    assert not revisions([orig, rev], CODE, date(2026, 9, 13))["pairs"]
    assert revisions([orig, rev], CODE, date(2026, 9, 15))["unknown_versions"] == 1
    pair = revisions([orig, rev], CODE, ASOF)["pairs"][0]
    assert pair["state"] == "catalogue_pair" and len(pair["urls"]) == 2
    assert pair["financial_delta"] is None and "2026" in pair["period"]
    for rows in ([rev], [rev, orig, orig]):
        assert revisions(rows, CODE, ASOF)["pairs"][0]["state"] == "review"
    with pytest.raises(ValueError):
        revisions([orig, rev], "002216.SZ", ASOF)
    rev.adjunct_url = "https://example.org/report"
    assert revisions([orig, rev], CODE, ASOF)["pairs"][0]["state"] == "review"


def test_two_versions_of_same_source_no_backdating_or_causal_claim():
    record = {
        "symbol": "WEC.US",
        "kind": "exhibit",
        "date": "2026-12-04",
        "version": DEC,
        "url": EXHIBITS[DEC],
    }
    day = date(2026, 12, 5)
    assert not research_edges(date(2026, 11, 6), [record])["edges"]
    assert research_edges(date(2026, 12, 4), [record])["forecast_changed"] is None
    for patch in (
        {"version": "stale"},
        {"url": "not-source"},
        {"kind": "secondary"},
        {"symbol": "TER.US"},
    ):
        assert len(research_edges(day, [record | patch])["edges"]) == 1
    out = research_edges(day, [record, record])
    assert len(out["edges"]) == 3 and out["distinct_sources"] == 1
    assert out["forecast_changed"] is False
    assert out["permit_approved"] is out["connected_gw"] is out["wafer_test_orders"] is None
