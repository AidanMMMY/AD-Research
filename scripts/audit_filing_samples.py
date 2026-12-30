"""Inspect selected public filings, no downloads, writes, OCR or archive operations.

python -m scripts.audit_filing_samples 445248 562752 13985 13988 644 562731
A layer match checks the selectable PDF text only. It cannot attest to table
layout, image contents, revision lineage, a complete filing or recoverability.
"""

import argparse
import json
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select, text

from app.core.database import SessionLocal
from app.models.cninfo_report import CninfoReport
from app.services import filing_evidence as evidence
from app.services.cninfo_report_service import _DEFAULT_PDF_DIR
from app.services.filing_changes import title_year

MAX_REPORTS = 12
MAX_BYTES = 48 * 1024**2
SH = ZoneInfo("Asia/Shanghai")


def layer_check(body, fmt, pages):
    """Only a literal prefix at the historical cap proves this specific loss."""
    layer = "\n".join(pages).strip()
    if not body.strip():
        return {"text_check": "empty"}
    if fmt != "text":
        return {"text_check": "not_comparable"}
    if body == layer:
        return {"text_check": "exact_layer"}
    if len(body) == 200_000 and layer.startswith(body):
        return {"text_check": "confirmed_prefix_cut", "missing_chars": len(layer) - len(body)}
    return {"text_check": "different_review"}


def inspect_one(report, root, remaining):
    state, path = evidence.physical(report, root)
    body = report.extracted_text or ""
    year = title_year(report.announcement_title, report.adjunct_type)
    row = {
        "id": report.id,
        "symbol": report.ts_code,
        "announcement": report.announcement_id,
        "source": report.source,
        "date": report.announcement_time.astimezone(SH).date().isoformat(),
        "period": report.adjunct_type,
        "stored_year": report.fiscal_year,
        "title_year": year,
        "revision_label": bool(evidence.REVISION.search(report.announcement_title)),
        "pdf": state,
        "status": report.extraction_status,
        "format": report.extracted_format,
        "text_chars": len(body),
        "has_text": bool(body.strip()),
    }
    if not path:
        return row, []
    size = path.stat().st_size
    row["bytes"] = size
    if size > remaining:
        row["inspection"] = "byte_budget"
        return row, []
    info, index = evidence.read_evidence(root, report)
    row.update(
        pdf=info["pdf"],
        indexed=info["indexed"],
        engine=info.get("engine"),
        fallback=info.get("fallback"),
        size_conflict=info.get("size_conflict"),
    )
    if info["pdf"] != "online" or info.get("index_error"):
        row["inspection"] = "integrity_review"
        return row, []
    stats, pages = evidence.describe_pdf(path)
    if stats["sha256"] != info.get("sha256"):
        row["inspection"] = "file_changed"
        return row, []
    cells = evidence.balance_candidates(pages)
    row.update(
        inspection="parsed",
        sha256=stats["sha256"],
        pages=stats["pages"],
        layer_chars=len("\n".join(pages).strip()),
        no_text=stats["no_text"],
        images=len(stats["images"]),
        image_only=sorted(set(stats["images"]) & set(stats["no_text"])),
        sparse=stats["sparse"],
        unreadable=stats["unreadable"],
        repaired=stats["repaired"],
        index_matches=index == pages if info["indexed"] else None,
        # Only return locators and status. No PDF content, private paths or amounts.
        balance_candidates=[
            {key: cell[key] for key in ("scope", "field", "unit", "periods", "header_page", "page")}
            | {"values_found_in_storage": all(n in body for n in cell["values"])}
            for cell in cells[:8]
        ],
        **layer_check(body, report.extracted_format, pages),
    )
    return row, [evidence.sha(page.encode()) for page in pages]


def pairs(rows, hashes):
    """Compare bytes and page order only. Never combine or replace versions."""
    output = []
    for i, first in enumerate(rows):
        if not hashes[i] or not first.get("title_year"):
            continue
        for j, other in enumerate(rows[:i]):
            if not hashes[j] or any(
                first[k] != other[k] for k in ("symbol", "title_year", "period")
            ):
                continue
            overlap = zip(hashes[i], hashes[j], strict=False)
            output.append(
                {
                    "ids": [other["id"], first["id"]],
                    "same_bytes": first["sha256"] == other["sha256"],
                    "same_page_count": len(hashes[i]) == len(hashes[j]),
                    # Different pagination may change every page footer. Do not
                    # equate a positional mismatch with a substantive revision.
                    "different_text_at_common_positions": (
                        [n for n, (a, b) in enumerate(overlap, 1) if a != b]
                        if len(hashes[i]) == len(hashes[j])
                        else None
                    ),
                }
            )
    return output


def audit(ids):
    if not 1 <= len(ids) <= MAX_REPORTS or min(ids) <= 0:
        raise ValueError("provide 1–12 positive public filing IDs")
    ids = list(dict.fromkeys(ids))
    m = CninfoReport
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout='6s'"))
        db.execute(text("SET LOCAL lock_timeout='1s'"))
        reports = {
            r.id: r for r in db.scalars(select(m).where(m.id.in_(ids), m.is_periodic.is_(True)))
        }
        db.expunge_all()
    # Never keep an idle database transaction open during PDF parsing.
    rows, hashes = [], []
    remaining = MAX_BYTES
    for rid in ids:
        if rid not in reports:
            rows.append({"id": rid, "inspection": "not_found"})
            hashes.append([])
            continue
        try:
            row, pages = inspect_one(reports[rid], _DEFAULT_PDF_DIR, remaining)
            if row.get("inspection") != "byte_budget":
                remaining -= row.get("bytes", 0)
        except Exception as exc:
            row, pages = {"id": rid, "inspection": "failed", "reason": type(exc).__name__}, []
            remaining = 0
        rows.append(row)
        hashes.append(pages)
    return {
        "checked_at": datetime.now(SH).isoformat(),
        "cold_recovery": "not_tested",
        "visual_review": "not_tested",
        "rows": rows,
        "pair_checks": pairs(rows, hashes),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ids", nargs="+", type=int)
    print(json.dumps(audit(parser.parse_args().ids), ensure_ascii=False))
