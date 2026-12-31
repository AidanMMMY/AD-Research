"""Low-volume review of pinned existing originals. Only disposable receipts are written."""

import json
import os
import subprocess
import sys
from datetime import UTC, datetime

from redis.exceptions import RedisError
from sqlalchemy import func, select, text

from app.config import get_settings
from app.core.database import SessionLocal
from app.core.redis_client import get_cache_redis_client
from app.models.cninfo_report import CninfoReport as Report
from app.services import atlas_depth as atlas
from app.services.atlas_depth_cash import EXTRA_ANNUAL, cash, key
from app.services.filing_changes import title_year
from app.services.filing_evidence import REVISION, describe_pdf, physical, sha

# The three mirrors have separate CNINFO catalogue entries. Never publish their
# figures, even when the PDF matches the pilot hash and both columns reconcile.
_MIRRORS = [
    (
        562727,
        "600383.SH",
        "金地集团",
        "2026-08-29",
        "AN202608281828635335",
        "085a7c36d4d5ea63012ddff09de1b8e7aae2fbf99a51b874491389b09a2b5497",
    ),
    (
        562742,
        "600026.SH",
        "中远海能",
        "2025-08-30",
        "AN202508291736485655",
        "8418db944d0a20df3f82d3389df449d3987d9e314a1a9f12feb0c897a90817fc",
    ),
    (
        562743,
        "600383.SH",
        "金地集团",
        "2025-08-30",
        "AN202508291736451271",
        "74f9355f7e8e36a8cc10610206eabedd4f08a245d893ae905c1d6481206e18a3",
    ),
]
_TAIL_IDS = {"600276.SH": 13988, "600026.SH": 176227}
_MAX_BYTES = 12 * 1024**2
_DAY = 86400


def queue():
    annual = {
        code: sample | {"code": code, "period": "annual", "tail_id": _TAIL_IDS.get(code)}
        for code, sample in (atlas._VERIFIED | EXTRA_ANNUAL).items()
    }
    # Explicit manifest. A new symbol or a changed PDF requires another review.
    items = [annual.pop(code) for code in _TAIL_IDS]
    for rid, code, name, day, aid, digest in _MIRRORS:
        items.append(
            {
                "code": code,
                "name": name,
                "year": int(day[:4]),
                "date": day,
                "period": "semi",
                "announcement": "eastmoney-" + aid,
                "sha256": digest,
                "tail_id": rid,
            }
        )
    return items + list(annual.values())


def tail(old, pages):
    """Prove an exact prefix and record locators, never persist the recovered text."""
    full = "\n".join(pages).strip()
    if not old or len(old) != 200_000 or len(full) <= len(old) or not full.startswith(old):
        return {"status": "not_exact_cut"}
    offset = len(pages[0].lstrip()) - len(pages[0])
    for n, page in enumerate(pages, 1):
        offset += len(page)
        if offset > len(old):
            break
        offset += 1
    return {
        "status": "exact_prefix",
        "missing": len(full) - len(old),
        "first_page": n,
        "old_sha256": sha(old.encode()),
        "candidate_sha256": sha(full.encode()),
        "last_nonempty": bool(pages[-1].strip()),
    }


def _source(db, sample):
    rows = atlas._catalogue(db, sample["code"], versions=True)
    selected = next((r for r in rows if r.announcement_id == sample["announcement"]), None)
    if not selected or (sample["tail_id"] and selected.id != sample["tail_id"]):
        raise ValueError("missing_edition")
    r = selected
    if sample["period"] == "annual":
        versions = [x for x in rows if atlas._annual_version(x, sample["year"])]
        if len(rows) > atlas._VERSION_LIMIT or len(versions) != 1:
            raise ValueError("version_conflict")
        if not atlas._original(rows, sample):
            raise ValueError("edition_or_original_mismatch")
    else:
        versions = [x for x in rows if title_year(x.announcement_title, "semi") == sample["year"]]
        aid = sample["announcement"].removeprefix("eastmoney-")
        if (
            r.source != "eastmoney"
            or r.name != sample["name"]
            or r.stock_code != r.ts_code[:6]
            or r.sec_code not in (None, "", r.stock_code)
            or r.adjunct_type != "semi"
            or not r.is_periodic
            or r.fiscal_year != sample["year"]
            or r not in versions
            or REVISION.search(r.announcement_title)
            or atlas._date(r) != sample["date"]
            or r.adjunct_url != f"https://pdf.dfcfw.com/pdf/H2_{aid}_1.pdf"
            or not atlas._matches_pdf(r, sample)
        ):
            raise ValueError("mirror_or_original_mismatch")
    old = None
    if sample["tail_id"]:
        old = db.scalar(
            select(func.substr(Report.extracted_text, 1, 200001)).where(
                Report.id == r.id, Report.extracted_format == "text"
            )
        )
    return r, [v.id for v in versions], old


def inspect(sample):
    """Isolated child entry. Returns scalar findings only, with no cache or database writes."""
    with SessionLocal() as db:
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SET TRANSACTION READ ONLY"))
            db.execute(text("SET LOCAL statement_timeout='4s'"))
            db.execute(text("SET LOCAL lock_timeout='500ms'"))
        row, versions, old = _source(db, sample)
    state, path = physical(row, atlas._DEFAULT_PDF_DIR)
    if state != "online" or path.stat().st_size > _MAX_BYTES:
        raise ValueError("missing_or_large")
    stats, pages = describe_pdf(path)
    if stats["sha256"] != sample["sha256"]:
        raise ValueError("original_changed")
    receipt = {
        "status": "review",
        "report_id": row.id,
        "versions": versions,
        "original": stats["sha256"],
        "pages": len(pages),
        "engine": stats["page_engine"],
        "repaired": stats["repaired"],
        "images": len(stats["images"]),
        "no_text": stats["no_text"][:20],
        "sparse": stats["sparse"][:20],
        "unreadable": stats["unreadable"][:20],
        "visual_verified": False,
        "cold_verified": False,
    }
    issues = []
    if sample["tail_id"]:
        receipt["tail"] = tail(old, pages)
        if receipt["tail"]["status"] != "exact_prefix":
            issues.append("legacy_changed")
    if sample["period"] != "annual":
        issues.append("mirror_identity_unresolved")
    if stats["no_text"] or stats["unreadable"] or stats["repaired"]:
        issues.append("page_integrity")
    try:
        cells = cash(pages, sample["year"], sample["period"])
        target = range(cells["header"], cells["end"] + 1)
        receipt["cash_pages"] = [cells["header"], cells["end"]]
        if set(target).intersection(stats["images"] + stats["sparse"]):
            issues.append("target_visual_review")
        if not issues:
            receipt.update(status="checked", cells=cells)
    except ValueError as exc:
        issues.append(str(exc))
    return receipt | {"issues": issues}


def _isolated(sample):
    # PyMuPDF runs outside scheduler threads; a corrupt file cannot crash the web process.
    proc = subprocess.run(
        [sys.executable, "-B", "-m", "app.services.atlas_depth_jobs", sample["announcement"]],
        capture_output=True,
        timeout=60,
        check=True,
    )
    return json.loads(proc.stdout)


def refresh(*, batch_size: int = 1):
    if not get_settings().cache_redis_url.strip():
        return {"skipped": True, "skip_reason": "dedicated_cache_missing"}
    items = queue()
    done = {}
    attempted = 0
    written = 0
    failed = []
    try:
        cache = get_cache_redis_client()
        existing = cache.mget([key(s) for s in items])
        for s, raw in zip(items, existing, strict=True):
            if raw is not None:
                continue
            attempted += 1
            try:
                receipt = _isolated(s)
            except (subprocess.SubprocessError, OSError, ValueError) as exc:
                receipt = {"status": "failed", "issues": [type(exc).__name__]}
            metadata = {k: s[k] for k in ("announcement", "code", "year", "period", "date")}
            receipt.update(metadata, checked_at=datetime.now(UTC).isoformat())
            value = json.dumps(receipt, ensure_ascii=False)
            if len(value) > 16384:
                return {"written": written, "failed": ["__job__"], "error": "receipt_too_large"}
            ttl = {"checked": 30 * _DAY, "review": 7 * _DAY, "failed": _DAY}[receipt["status"]]
            if cache.set(key(s), value, ex=ttl, nx=True):
                if cache.get(key(s)) != value:
                    return {"written": written, "failed": ["__job__"], "error": "cache_readback"}
                done[s["announcement"]] = receipt
                if receipt["status"] == "checked":
                    written += 1
                elif receipt["status"] == "failed":
                    failed.append(s["announcement"])
            if attempted >= max(1, min(batch_size, 2)):
                break
    except RedisError:
        return {
            "written": written,
            "per_source": done,
            "failed": ["__job__"],
            "error": "cache_error",
        }
    if not done:
        return {"skipped": True, "skip_reason": "all_reviews_current"}
    result = {
        "written": written,
        "per_source": done,
        "failed": failed if written or not failed else ["__job__"],
    }
    if any(r["status"] == "review" for r in done.values()):
        result["partial_reason"] = "manual_review"
    return result


if __name__ == "__main__":
    if hasattr(os, "nice"):
        os.nice(10)
    selected = next(s for s in queue() if s["announcement"] == sys.argv[1])
    try:
        output = inspect(selected)
    except Exception as exc:
        # Never echo SQL, local paths, PDF text or upstream payloads.
        reason = (
            str(exc)
            if type(exc) is ValueError
            and str(exc)
            in {
                "missing_edition",
                "version_conflict",
                "edition_or_original_mismatch",
                "mirror_or_original_mismatch",
                "missing_or_large",
                "original_changed",
                "pdf_pages",
                "pdf_size",
                "page_text_budget",
                "pdf_envelope",
            }
            else type(exc).__name__
        )
        output = {"status": "failed", "issues": [reason]}
    print(json.dumps(output))
