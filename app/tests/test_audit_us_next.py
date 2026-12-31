"""Synthetic inputs for the offline US review. No application or DB imports."""

import hashlib
import json
from datetime import date

import pytest

from scripts import audit_us_next as audit

ASOF = date(2026, 12, 31)
SESSION = date(2026, 12, 30)
CODE = "ABC.US"
ROW = {
    "code": CODE,
    "ticker": "ABC",
    "name": "Example",
    "exchange": "NYSE",
    "currency": "USD",
    "has_cap": False,
    "has_profile": False,
    "trade_date": SESSION.isoformat(),
    "volume": 900,
    "close": "12.125",
    "is_synthetic": False,
    "cik": "0000001234",
    "company_name": "Example Corp",
    "symbol_count": 1,
    "form_type": "10-Q",
    "report_period": "2026-09-30",
    "filing_date": "2026-10-20",
    "created_at": "2026-10-25T10:00:00Z",
    "extraction_status": "pending",
    "same_day": 1,
    "accession_number": "0000123456-26-000123",
    "primary_document": "abc-20260930.htm",
}


@pytest.fixture
def fixture_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(audit, "APP", tmp_path)
    monkeypatch.setattr(audit, "SCOPE", {"ABC"})
    (tmp_path / "services").mkdir()
    (tmp_path / "data/static").mkdir(parents=True)
    files = {
        "nasdaqlisted": "Symbol|Security Name|Market Category|Test Issue|Financial Status|ETF|NextShares\nABC|Example Corporation - Common Stock|Q|N|N|N|N\n",
        "otherlisted": "ACT Symbol|Security Name|Exchange|CQS Symbol|ETF|Test Issue|NASDAQ Symbol\n",
    }
    snapshot = {"as_of": "2026-12-24", "files": {}}
    for key, body in files.items():
        (tmp_path / f"{key}.txt").write_text(body)
        snapshot["files"][key] = hashlib.sha256(body.encode()).hexdigest()
    item = {"cik": ROW["cik"], "name": ROW["name"]}
    for key, data in {
        "services/venue_snapshot": {**snapshot, "stocks": {CODE: ["NASDAQ", "Example"]}},
        "services/us_profile_candidates": {**snapshot, "instruments": {}},
        "services/us_profile_review": {"directory": snapshot["as_of"], "candidates": {}},
        "services/atlas_us": {"as_of": ASOF.isoformat(), "items": {CODE: item}},
        "data/static/sec_tickers": {"tickers": {"ABC": item}},
    }.items():
        (tmp_path / f"{key}.json").write_text(json.dumps(data))
    return tmp_path


def test_one_candidate_preserves_sources_and_does_not_supply_shares(fixture_dir):
    result = audit.audit(fixture_dir, [ROW], ASOF, SESSION)
    candidate = result["pending_cover_and_quote_checks"][CODE]
    assert candidate["venue"] == "NASDAQ" and candidate["inventory_venue_mismatch"]
    assert candidate["close_usd"] == "12.125"
    assert candidate["subcent_close"] and candidate["volume"] == 900
    assert candidate["extraction_status"] == "pending"
    assert "shares" not in candidate and "market_cap" not in candidate
    assert "/1234/000012345626000123/" in candidate["document_target"]
    sql = audit.export_sql(ASOF, SESSION)
    assert sql.startswith("BEGIN READ ONLY;") and sql.endswith("ROLLBACK;")
    assert "is_synthetic IS FALSE" in sql and "DATE '2026-12-30'" in sql


@pytest.mark.parametrize(
    "overrides",
    [
        {"cik": "0000044444"},
        {"company_name": "Other Corp"},
        {"symbol_count": 2},
        {"same_day": 2},
        {"trade_date": "2026-12-29"},
        {"currency": "EUR"},
        {"close": "NaN"},
        {"has_profile": True},
        {"is_synthetic": True},
        {"volume": 0},
        {"form_type": "20-F"},
        {"form_type": "10-Q/A"},
        {"filing_date": "2027-01-01"},
        {"created_at": "2027-01-02T10:00:00Z"},
        {"created_at": None},
        {"primary_document": "../a.htm"},
    ],
)
def test_holds(fixture_dir, overrides):
    assert CODE in audit.audit(fixture_dir, [{**ROW, **overrides}], ASOF, SESSION)["holds"]


def test_previous_and_multiple_matches(fixture_dir):
    assert CODE in audit.audit(fixture_dir, [ROW, ROW], ASOF, SESSION)["holds"]
    review = fixture_dir / "services/us_profile_review.json"
    review.write_text(json.dumps({"directory": "2026-12-24", "candidates": {CODE: {}}}))
    assert audit.audit(fixture_dir, [ROW], ASOF, SESSION)["holds"][CODE] == "prior_review"


@pytest.mark.parametrize("security", ["Class A Common Stock", "American Depositary Shares"])
def test_wrong_security_type_even_with_new_hash(fixture_dir, security):
    path = fixture_dir / "nasdaqlisted.txt"
    path.write_text(path.read_text().replace("Common Stock", security))
    snapshot = json.loads((fixture_dir / "services/venue_snapshot.json").read_text())
    with pytest.raises(ValueError, match="hash_mismatch"):
        audit.directory_rows(fixture_dir, snapshot)
    snapshot["files"]["nasdaqlisted"] = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="security_mismatch"):
        audit.directory_rows(fixture_dir, snapshot)
