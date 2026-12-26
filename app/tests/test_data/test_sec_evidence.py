"""SEC issuer reuse, disclosure identity, access limits and honest run counts."""
from datetime import date
from unittest.mock import Mock

import pytest

from app.data.pipelines.sec_edgar import SecEdgarPipeline
from app.data.providers.sec_edgar_provider import SecAccessPaused, SecEdgarProvider
from app.models.sec_filing import SecFiling
from app.services.sec_filing_service import SecFilingService, filing_index

CIK = "0000320193"
PERIOD = date(2024, 9, 28)
DAY = date(2024, 11, 1)
ID = "0000320193-24-000123"
AMENDMENT = "0000320193-24-000124"


def filing(accession=ID, form="10-K"):
    return SecFiling(
        accession_number=accession, cik=CIK, ticker="AAPL", form_type=form,
        filing_date=DAY, report_period=PERIOD, extraction_status="pending",
    )


def facts(accession=ID, form="10-K", value=25):
    return {
        "accn": accession, "form": form, "filed": DAY.isoformat(),
        "end": PERIOD.isoformat(), "val": value,
    }


def configure(job, monkeypatch, observations):
    mock = Mock(return_value={
        "cik": 320193,
        "facts": {"us-gaap": {"Assets": {"units": {"USD": observations}}}},
    })
    monkeypatch.setattr(job.provider, "load_ticker_to_cik_map", lambda: {"AAPL": CIK})
    monkeypatch.setattr(job.provider, "fetch_submissions", lambda cik: {
        "cik": cik, "filings": {"recent": {"form": []}},
    })
    monkeypatch.setattr(job.provider, "fetch_company_facts", mock)
    return mock


def test_separate_amendment_and_original_from_one_response(db_session, monkeypatch):
    original, revision = filing(), filing(AMENDMENT, "10-K/A")
    db_session.add_all([original, revision])
    db_session.commit()
    job = SecEdgarPipeline(db_session)
    request = configure(job, monkeypatch, [
        facts(), facts(AMENDMENT, "10-K/A", 26), facts(AMENDMENT, "10-K", 27),
        {**facts(), "end": "2023-09-28"}, facts(value=float("inf")), facts(value=True),
    ])
    result = job.run()
    assert result.quality == "success" and result.records == 2
    request.assert_called_once_with(CIK)
    assert job._log.extra_data["companyfacts"] == {"selected": 2, "requested": 1, "verified": 2}
    for record, value in ((original, 25), (revision, 26)):
        assert record.extraction_status == "success"
        assert [(m["value"], m["ticker"]) for m in record.extracted_metrics] == [(value, "AAPL")]
    assert job.run().quality == "skipped"
    request.assert_called_once()


def test_failure_keeps_other_facts_and_does_not_relabel_existing_success(db_session, monkeypatch):
    original, revision = filing(), filing(AMENDMENT, "10-K/A")
    db_session.add_all([original, revision])
    db_session.commit()
    job = SecEdgarPipeline(db_session)
    configure(job, monkeypatch, [facts()])
    result = job.run()
    assert result.quality == job._log.status == "partial"
    assert result.records == 1
    assert revision.extraction_status == "failed"
    assert revision.extracted_metrics == {"_error": "no_verified_facts"}
    assert not job.service.save_verified_metrics(original, CIK, [])
    assert original.extraction_status == "success"
    assert original.extracted_metrics[0]["value"] == 25


@pytest.mark.parametrize("status", [403, 429])
def test_access_pause_stops_all_remaining_requests(db_session, monkeypatch, status):
    db_session.add(filing())
    db_session.commit()
    job = SecEdgarPipeline(db_session)
    request = configure(job, monkeypatch, [])
    monkeypatch.setattr(job.provider, "load_ticker_to_cik_map", lambda: {"A": CIK, "B": "0000789019"})
    get = Mock(side_effect=SecAccessPaused(status))
    monkeypatch.setattr(job.provider, "fetch_submissions", get)
    result = job.run_with_retry(max_attempts=2)
    assert not result.success and result.quality == "failed"
    assert job._log.extra_data["access_paused"]
    assert str(status) in job._log.error_msg
    get.assert_called_once()
    request.assert_not_called()
    assert db_session.query(SecFiling).one().extraction_status == "pending"


def test_unavailable_facts_are_not_permanent_failures(db_session, monkeypatch):
    db_session.add(filing())
    db_session.commit()
    job = SecEdgarPipeline(db_session)
    request = configure(job, monkeypatch, [])
    request.side_effect = TimeoutError("private upstream details")
    result = job.run()
    assert result.quality == "partial"
    assert result.records == 0
    assert "private" not in job._log.error_msg
    assert job._log.extra_data["companyfacts"]["deferred"] == 1
    assert db_session.query(SecFiling).one().extraction_status == "pending"


def test_issuer_identity_and_accession_links(db_session):
    service = SecFilingService(db_session)
    service.provider = Mock()
    service.provider.fetch_submissions.return_value = {"cik": 1, "filings": {"recent": {}}}
    service.provider.load_ticker_to_cik_map.return_value = {"AAPL": CIK}
    with pytest.raises(ValueError, match="issuer mismatch"):
        service.sync_filings_for_ticker("AAPL.US")
    assert filing_index(CIK, ID) == "https://www.sec.gov/Archives/edgar/data/320193/0000320193-24-000123-index.html"
    assert filing_index(CIK, "0001193125-15-118890").endswith("/320193/0001193125-15-118890-index.html")
    assert filing_index(CIK, "../../malformed") is None
    assert filing_index("0", ID) is None


def test_provider_429_never_retries_or_logs_contact(monkeypatch, caplog):
    provider = SecEdgarProvider(user_agent="private-contact")
    get = Mock(return_value=Mock(status_code=429, headers={"Retry-After": "60"}))
    monkeypatch.setattr(provider._session, "get", get)
    with pytest.raises(SecAccessPaused):
        provider.fetch_company_facts(CIK)
    get.assert_called_once()
    assert "private-contact" not in caplog.text


def test_duplicate_and_conflicting_disclosures_do_not_move_verified_facts(db_session):
    service = SecFilingService(db_session)
    item = {
        "cik": CIK, "ticker": "AAPL", "form_type": "10-K", "filing_date": DAY,
        "report_period": PERIOD, "accession_number": ID, "extraction_status": "pending",
        "source": "sec_edgar",
    }
    assert service._upsert_records([item, item]) == 1
    assert service._upsert_records([{**item, "ticker": "ALIAS"}]) == 0
    with pytest.raises(ValueError, match="identity changed"):
        service._upsert_records([{**item, "form_type": "10-K/A"}])
    assert db_session.query(SecFiling).one().ticker == "AAPL"
