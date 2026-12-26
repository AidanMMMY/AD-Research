"""Local, immutable disclosure evidence. Text and visual verification are separate."""

import gzip
import hashlib
import json
import logging
import os
import re
import shutil
import zlib
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

log = logging.getLogger(__name__)
MAX_CHARS = 2_000_000
MAX_PDF = 64 * 1024**2
RESERVE = 12 * 1024**3
REVISION = re.compile("修订|更正|更新|修正|补充")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def physical(report, root: Path):
    """File observed now, not a promise that a path in the DB is valid."""
    if not report.file_path:
        return "unlinked", None
    path = Path(report.file_path)
    try:
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            return "outside_root", None
        if not path.is_file():
            return "missing", None
        with path.open("rb") as handle:
            if handle.read(5) != b"%PDF-":
                return "invalid", None
            handle.seek(max(0, path.stat().st_size - 1024))
            if b"%%EOF" not in handle.read():
                return "invalid", None
        return "online", path
    except (OSError, RuntimeError):
        return "unreadable", None


def describe_pdf(path: Path):
    """Bounded parser for worker/offline use only. Never invoked by a GET."""
    import pymupdf

    if path.stat().st_size > MAX_PDF:
        raise ValueError("pdf_size")
    data = path.read_bytes()
    if not data.startswith(b"%PDF-") or b"%%EOF" not in data[-1024:]:
        raise ValueError("pdf_envelope")
    stats = {
        "sha256": sha(data),
        "bytes": len(data),
        "no_text": [],
        "images": [],
        "sparse": [],
        "unreadable": [],
        "table_review": [],
        "page_engine": "PyMuPDF " + pymupdf.VersionBind,
    }
    pages = []
    total = 0
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        if doc.needs_pass or not 1 <= len(doc) <= 600:
            raise ValueError("pdf_pages")
        stats.update(pages=len(doc), repaired=doc.is_repaired)
        for n in range(1, len(doc) + 1):
            try:
                page = doc[n - 1]
                content = page.get_text()
                images = len(page.get_image_info())
            except Exception:
                stats["unreadable"].append(n)
                pages.append("")
                continue
            total += len(content)
            if total > MAX_CHARS:
                raise ValueError("page_text_budget")
            pages.append(content)
            if images:
                stats["images"].append(n)
            count = len(content.strip())
            if not count:
                stats["no_text"].append(n)
            elif count < 60:
                stats["sparse"].append(n)
            # Numeric rows are candidates, never a claim that a cell is correct.
            if len(re.findall(r"\d[\d,]*\.\d{2}\b", content)) >= 6:
                stats["table_review"].append(n)
        stats["repaired"] |= doc.is_repaired
    stats["page_chars"] = total
    return stats, pages


def identity(report):
    return {
        "source": report.source,
        "id": report.announcement_id,
        "symbol": report.ts_code,
        "url": report.adjunct_url,
        "title": report.announcement_title,
        "year": report.fiscal_year,
        "period": report.adjunct_type,
        "revision": bool(REVISION.search(report.announcement_title)),
    }


def _key(root, report, digest):
    """Content identity includes catalogue version and DB text, avoiding mutable pointers."""
    identity_hash = sha(json.dumps(identity(report), sort_keys=True).encode())
    text_hash = sha((report.extracted_text or "").encode())
    return (
        root
        / ".filing-evidence-v1"
        / digest[:2]
        / digest
        / (identity_hash + "-" + text_hash + ".json.gz")
    )


def persist_index(root: Path, report, engine: str, fallback: bool, *, acquired=None):
    """Build once for new text. Never replace a prior index or an original."""
    state, path = physical(report, root)
    if path is None:
        raise ValueError(state)
    if shutil.disk_usage(root).free < RESERVE:
        raise ValueError("disk_reserve")
    stats, pages = describe_pdf(path)
    digest = stats["sha256"]
    if acquired and acquired.get("sha256") != digest:
        raise ValueError("source_digest")
    stats.update(
        engine=engine,
        fallback=fallback,
        indexed_at=datetime.now(UTC).isoformat(),
        text_sha256=sha(report.extracted_text.encode()),
        format=report.extracted_format,
        text_chars=len(report.extracted_text),
        truncated=False,
        quality="review",
        visual_verified=False,
        cold_verified=False,
        catalogue=identity(report),
        acquired=acquired,
    )
    target = _key(root, report, digest)
    target.parent.mkdir(exist_ok=True, parents=True)
    stats["cells"] = balance_candidates(pages)[:40]
    stats["alignment_review"] = any(
        v not in report.extracted_text for row in stats["cells"] for v in row["values"]
    )
    if report.extracted_format == "text" and engine == "PyMuPDF":
        stats["text_matches_pages"] = report.extracted_text == "\n".join(pages).strip()
    payload = json.dumps({"meta": stats, "pages": pages}, ensure_ascii=False).encode()
    if len(payload) > 12 * 1024**2:
        raise ValueError("index_budget")
    if not target.exists():
        with NamedTemporaryFile(dir=target.parent) as tmp:
            tmp.write(gzip.compress(payload, compresslevel=3, mtime=0))
            tmp.flush()
            os.fsync(tmp.fileno())
            try:
                os.link(tmp.name, target)
            except FileExistsError:
                pass
    return stats


def record_index(root, report, engine, fallback=False, **kwargs):
    # Never lose the original or DB text because indexing failed. Missing
    # sidecars remain explicitly unverified, and are eligible for local review.
    try:
        return persist_index(root, report, engine, fallback, **kwargs)
    except Exception as exc:
        log.warning("filing_index_pending report=%s reason=%s", report.id, type(exc).__name__)
        return None


def read_evidence(root: Path, report):
    from app.services.filing_changes import title_year

    state, path = physical(report, root)
    body = report.extracted_text or ""
    cap = MAX_CHARS if report.extracted_format == "md" else 200_000
    info = {
        "title_year": title_year(report.announcement_title, report.adjunct_type),
        "pdf": state,
        "has_text": bool(body.strip()),
        "text_chars": len(body),
        "possible_cut": len(body) == cap,
        "quality": "unverified",
        "cold_verified": False,
        "visual_verified": False,
        "indexed": False,
        "revision": bool(REVISION.search(report.announcement_title)),
    }
    if path is None:
        return info, []
    try:
        size = path.stat().st_size
        info["bytes"] = size
        info["size_conflict"] = report.file_size not in (None, 0, size)
        if size > MAX_PDF:
            info["oversize"] = True
        if size > 128 * 1024**2:
            return info, []
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        info["sha256"] = digest
        try:
            raw = json.loads(getattr(report, "raw_payload", None) or "{}")
            expected = raw.get("verified_copy", {}).get("sha256")
        except (ValueError, AttributeError, TypeError):
            expected = None
        if expected and expected != digest:
            info["pdf"] = "checksum_conflict"
            return info, []

        target = _key(root, report, digest)
        if not target.is_file():
            return info, []
        with gzip.open(target, "rb") as stream:
            buf = stream.read(12 * 1024**2 + 1)
        if len(buf) > 12 * 1024**2:
            raise ValueError("index_budget")
        doc = json.loads(buf)
        meta = doc["meta"]
        pages = doc["pages"]
        if (
            meta["sha256"] != digest
            or meta["catalogue"] != identity(report)
            or meta["text_sha256"] != sha(body.encode())
            or meta["pages"] != len(pages)
            or not all(isinstance(p, str) for p in pages)
        ):
            raise ValueError("mismatch")
        for key in (
            "pages",
            "no_text",
            "images",
            "unreadable",
            "sparse",
            "table_review",
            "repaired",
            "engine",
            "fallback",
            "indexed_at",
            "page_engine",
        ):
            info[key] = meta[key]
        info["cells"] = meta.get("cells", [])
        info["alignment_review"] = meta.get("alignment_review", False)
        info["text_matches_pages"] = meta.get("text_matches_pages")
        info.update(indexed=True, possible_cut=False, quality="review")
        return info, pages
    except (OSError, EOFError, KeyError, TypeError, ValueError, zlib.error):
        info["index_error"] = True
        return info, []


def search_evidence(root, report, query):
    info, pages = read_evidence(root, report)
    results = []
    term = query.strip().casefold()
    if len(term) < 2:
        return []
    for page, text in enumerate(pages or [report.extracted_text or ""], 1):
        pos = text.casefold().find(term)
        if pos >= 0:
            results.append(
                {
                    "page": page if info["indexed"] else None,
                    "excerpt": text[max(0, pos - 75) : pos + len(term) + 110],
                }
            )
        if len(results) == 12:
            break
    return results


def balance_candidates(pages: list[str]):
    """Strict two-column balance sheet anchors, never a substitute for a table parser.

    Carry the scope only onto the next page of an unfinished assets section.
    Do not coerce a blank into zero. Ambiguous rows require manual inspection.
    """
    out = []
    amount = r"(-?\d{1,3}(?:,\d{3})*\.\d{2}|-?\d+\.\d{2})"
    cells = re.compile(
        r"(货币资金|资产总计|Cash and bank balances|Total assets)\s+(?:(\d{1,3})\s+)?"
        + amount
        + r"\s+"
        + amount
        + r"(?![\d,.]|\s+[-\d,]+\.\d{2})",
        re.I,
    )
    for index, page in enumerate(pages):
        condensed = re.sub(r"\s+", " ", page.replace("|", " "))
        header = re.search(
            r"(合并|母公司)资产负债表\s*(20\d\d)\s*年\s*12\s*月\s*31\s*日|(Consolidated|Parent company) balance sheet as of December 31, (20\d\d)",
            condensed,
            re.I,
        )
        if not header:
            continue
        year = int(header[2] or header[4])
        scope = (header[1] or header[3]).lower()
        head = condensed[header.end() : header.end() + 290]
        if header[1]:
            if not re.search(r"单位[：:]\s*元\s*币种[：:]\s*人民币", head):
                continue
            if not re.search(
                rf"项目\s*(?:附注\s*)?{year}年12月31日\s*{year-1}年12月31日", head.replace(" ", "")
            ):
                continue
        elif (
            "Expressed in RMB Yuan" not in head
            or f"Closing balance December 31, {year-1}" not in head
        ):
            continue
        first = condensed[header.end() :]
        if not re.search(r"货币资金|Cash and bank balances", first, re.I):
            continue
        for offset, part in enumerate([first, *pages[index + 1 : index + 2]]):
            if offset and re.search("资产负债表|利润表|balance sheet|income statement", part, re.I):
                break
            segment = re.split(
                r"流动负债[：:]|Current liabilities:",
                part.replace("|", " "),
                maxsplit=1,
                flags=re.I,
            )[0]
            for match in cells.finditer(segment):
                name = match[1].lower()
                if offset and name not in ("资产总计", "total assets"):
                    continue
                out.append(
                    {
                        "statement": "balance_sheet",
                        "scope": "consolidated" if scope in ("合并", "consolidated") else "parent",
                        "unit": "CNY",
                        "periods": [f"{year}-12-31", f"{year-1}-12-31"],
                        "field": name,
                        "note": match[2],
                        "values": [match[3], match[4]],
                        "header_page": index + 1,
                        "page": index + offset + 1,
                        "status": "review",
                        "raw": match[0],
                    }
                )
            if re.search(r"资产总计|Total assets|流动负债[：:]|Current liabilities:", part, re.I):
                break
    return out


def retention(report, info, *, priority, latest):
    reasons = []
    if priority:
        reasons.append("priority")
    if latest:
        reasons.append("latest")
    if REVISION.search(report.announcement_title):
        reasons.append("revision")
    if info["pdf"] != "online":
        reasons.append("recover_original")
    if info.get("alignment_review") or info.get("possible_cut") or not info.get("has_text"):
        reasons.append("text_review")
    if any(
        info.get(key)
        for key in (
            "sparse",
            "images",
            "no_text",
            "unreadable",
            "repaired",
            "size_conflict",
            "index_error",
        )
    ):
        reasons.append("page_review")
    if not info.get("visual_verified"):
        reasons.append("unverified")
    return {
        "tier": "hold_online" if reasons else "archive_candidate",
        "reasons": reasons,
        "release_allowed": False,
    }


def queue_for(report, info):
    if info["pdf"] != "online":
        if info["has_text"] or report.file_path or report.md_path:
            return "restore_review"
        if report.extraction_status == "failed":
            return "failure_review"
        return "revision_review" if info["revision"] else "source_review"
    if info.get("unreadable") or info.get("no_text") or info.get("sparse"):
        return "ocr_review"
    if (
        not info["has_text"]
        or info.get("alignment_review")
        or info["possible_cut"]
        or not info["indexed"]
    ):
        return "local_review"
    return "table_review"
