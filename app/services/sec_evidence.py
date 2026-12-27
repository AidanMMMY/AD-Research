"""Read-only projection of filing-specific Companyfacts for the research UI."""

import math
import re
from datetime import date
from decimal import Decimal

from app.models.sec_filing import SecFiling

_INSTANT = {
    "Assets",
    "Liabilities",
    "StockholdersEquity",
    "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
}
_DURATION = {
    "Revenues",
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
    "NetIncomeLoss",
    "Revenue",
    "ProfitLoss",
}


def _context(row: SecFiling, fact: dict) -> tuple | None:
    concept = fact.get("concept")
    unit = fact.get("unit")
    start = fact.get("period_start")
    namespace = fact.get("namespace")
    value = fact.get("value")
    if (
        not row.report_period
        or row.report_period > row.filing_date
        or fact.get("cik") != row.cik
        or fact.get("accession") != row.accession_number
        or fact.get("form") != row.form_type
        or fact.get("period_end") != row.report_period.isoformat()
        or fact.get("filed") != row.filing_date.isoformat()
        or namespace not in ("us-gaap", "ifrs-full")
        or not isinstance(concept, str)
        or not isinstance(unit, str)
        or not re.fullmatch(r"[A-Z]{3}", unit)
        or type(value) not in (int, float)
        or (isinstance(value, float) and not math.isfinite(value))
    ):
        return None
    if concept in _INSTANT:
        if start is not None:
            return None
    elif concept in _DURATION and isinstance(start, str):
        try:
            first = date.fromisoformat(start)
        except ValueError:
            return None
        if first.isoformat() != start or first > row.report_period:
            return None
    else:
        return None
    return namespace, concept, unit, start


def filing_evidence(row: SecFiling) -> dict:
    """Keep unlike periods separate. Never pick a winner among conflicting values."""
    metrics = row.extracted_metrics
    contexts: dict[tuple, set[Decimal]] = {}
    excluded = 0
    if row.extraction_status == "success" and isinstance(metrics, list):
        for item in metrics:
            key = _context(row, item) if isinstance(item, dict) else None
            if key is None:
                excluded += 1
                continue
            contexts.setdefault(key, set()).add(Decimal(str(item["value"])))
    evidence = []
    conflicts = 0
    for (namespace, concept, unit, start), values in contexts.items():
        if len(values) != 1:
            conflicts += 1
            continue
        evidence.append(
            {
                "namespace": namespace,
                "concept": concept,
                "unit": unit,
                "period_start": start,
                "value": format(next(iter(values)), "f"),
            }
        )
    return {
        "evidence": evidence,
        "conflicting_contexts": conflicts,
        "excluded_observations": excluded,
    }
