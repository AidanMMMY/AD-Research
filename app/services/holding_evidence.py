"""Read-only checks on the disclosed portion of an ETF, never the whole fund."""

import re
from collections import Counter
from datetime import date
from decimal import Decimal
from math import isfinite

_CN_EQUITY = re.compile(r"(\d{6})(?:\.(SH|SS|SZ|BJ))?")


def ambiguous_codes(codes: set[str]) -> bool:
    """Bare mainland tickers may be aliases. Don't strip other venues/share classes."""
    for code in codes:
        match = _CN_EQUITY.fullmatch(code)
        if match and match[2] and match[1] in codes:
            return True
        if code.endswith((".US", ".HK", ".JP")) and code.rsplit(".", 1)[0] in codes:
            return True
    return False


def snapshot_evidence(rows: list, as_of: date | None) -> dict:
    counts = Counter((r.source or "").strip() or "unknown" for r in rows)
    source = next(iter(counts)) if len(counts) == 1 and "unknown" not in counts else None
    issues = []
    if not rows:
        issues.append("missing_period")
    if not as_of:
        issues.append("undated")
    if any(r.snapshot_date is not None and r.snapshot_date != as_of for r in rows):
        issues.append("date_conflict")
    if len(counts) > 1:
        issues.append("mixed_sources")
    codes = {r.holding_code.strip().upper() for r in rows}
    if "" in codes or len(codes) != len(rows) or ambiguous_codes(codes):
        issues.append("ambiguous_codes")
    if len(rows) > 10:
        issues.append("over_ten")
    weights = [r.weight for r in rows if r.weight is not None]
    if len(weights) != len(rows):
        issues.append("missing_weight")
    if any(not isfinite(w) or w < 0 or w > 1 for w in weights):
        issues.append("invalid_weight")
    elif sum(weights) > Decimal("1.005"):
        issues.append("excess_weight")

    # Keep legacy subtotals for unambiguous rows. Short lists and missing
    # attribution are not eligible for concentration, trend or membership KPIs.
    subtotal = None if issues else float(sum(weights))
    if "unknown" in counts:
        issues.append("unknown_source")
    if 0 < len(rows) < 10:
        issues.append("under_ten")
    return {
        "source": source,
        "source_counts": dict(sorted(counts.items())),
        "quality_issues": issues,
        "total_weight": subtotal,
    }


def comparison_issues(
    before: dict, after: dict, start: date, end: date, codes: set[str]
) -> list[str]:
    issues = list(dict.fromkeys(before["quality_issues"] + after["quality_issues"]))
    if start >= end:
        issues.append("invalid_order")
    if before["source"] != after["source"] and not {"mixed_sources", "missing_period"} & set(
        issues
    ):
        issues.append("source_change")
    if (
        ambiguous_codes({code.strip().upper() for code in codes})
        and "ambiguous_codes" not in issues
    ):
        issues.append("ambiguous_codes")
    return issues
