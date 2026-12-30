"""Fixed read-only disclosure drill. Run python -m scripts.audit_evidence_cutoffs.

The dates test observed catalogue/extract clocks, not historical PDF availability.
Inspect four preselected Q1 originals and three annual checksums. Use --tails
instead for the separate five-file recovery queue. Never output the PDF text.
"""

import argparse
import json
import re
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.orm import defer

from app.core.database import SessionLocal
from app.models.cninfo_report import CninfoReport as Filing
from app.services.cninfo_report_service import _DEFAULT_PDF_DIR
from app.services.filing_changes import title_year
from app.services.filing_evidence import REVISION, describe_pdf, physical, sha
from app.services.filing_peers import CUTOFF, SAMPLES, compare_company

CN = ZoneInfo("Asia/Shanghai")
# Issuer, announcement, disclosure day, statement header pages, immutable PDF digest.
Q1 = {
    "600779.SH": (
        "1225259501",
        "2026-04-30",
        9,
        11,
        "1416a0bd7b2d27b1a4a883ac1a038c6bde0a32018a1094071d698e4d99a0eeb2",
    ),
    "603369.SH": (
        "1225244905",
        "2026-04-29",
        8,
        10,
        "376cac9ad9a7fd01e8b98642e70458d0dcc8316b4979e1d774575009ecc79a9a",
    ),
    "603589.SH": (
        "1225145247",
        "2026-04-23",
        7,
        9,
        "34d109c0b29adb83d1d92f2ddb3f1b95638972206560470a435199108e1e9cf1",
    ),
    "688200.SH": (
        "1225240548",
        "2026-04-29",
        8,
        10,
        "7984e988b06ef8453e0da11b56a7b0f86737f6d8c40e774c2f389509e9345968",
    ),
}
MONEY = r"-?\d{1,3}(?:,\d{3})+\.\d{2}"


def available(row, cutoff):
    if row.announcement_time > cutoff:
        return "not_disclosed"
    if row.created_at > cutoff:
        return "not_catalogued"
    if not row.extracted_at or row.extracted_at > cutoff or row.extraction_status != "extracted":
        return "catalogue_only"
    return "extraction_timestamp_present"


def versions(rows, symbol, period, cutoff):
    return [
        row
        for row in rows
        if row.ts_code == symbol
        and row.adjunct_type == period
        and max(row.created_at, row.announcement_time) <= cutoff
        and (
            title_year(row.announcement_title, period) == 2026
            or ("2026" in row.announcement_title and REVISION.search(row.announcement_title))
        )
    ]


def statement(pages, page, name, labels):
    # Read only the reviewed header and one continuation. Never cross into another statement.
    body = [re.sub(r"\s+", "", p) for p in pages[page - 1 : page + 1]]
    if not body or body[0].count(name) != 1:
        raise ValueError("header")
    first = body[0].split(name)[1]
    scope = r"2026年1—3月编制单位：.{1,30}单位：元币种[:：]人民币审计类型：未经审计"
    if not re.match(scope, first):
        raise ValueError("unit_or_period")
    content = re.split("母公司|合并(?:利润表|现金流量表|资产负债表)", first + "".join(body[1:]))[0]
    order = "项目2026年第一季度2025年第一季度"
    if content.count(order) != 1:
        raise ValueError("column_order")
    cells = {}
    for key, label in labels.items():
        hits = list(re.finditer(re.escape(label) + f"({MONEY})({MONEY})(?![0-9.,])", content))
        if len(hits) != 1 or hits[0].start() < content.index(order):
            raise ValueError("ambiguous_cell:" + key)
        a, b = [Decimal(v.replace(",", "")) for v in hits[0].groups()]
        cells[key] = {
            "page": page + int(hits[0].start() >= len(first)),
            "current": a,
            "prior": b,
            "delta": a - b,
        }
    return cells


def extract(pages, pl, cf):
    cells = statement(pages, pl, "合并利润表", {"revenue": "其中：营业收入"})
    cells.update(
        statement(
            pages,
            cf,
            "合并现金流量表",
            {
                "receipts": "销售商品、提供劳务收到的现金",
                "incoming": "经营活动现金流入小计",
                "paid": "经营活动现金流出小计",
                "tax": "支付的各项税费",
                "net": "经营活动产生的现金流量净额",
            },
        )
    )
    for col in ("current", "prior"):
        if cells["incoming"][col] - cells["paid"][col] != cells["net"][col]:
            raise ValueError("cash_identity")
    return cells


def inspect(rows, symbol):
    aid, day, pl, cf, digest = Q1[symbol]
    selected = versions(rows, symbol, "q1", CUTOFF)
    if len(selected) != 1:
        raise ValueError("missing_or_competing_version")
    row = selected[0]
    if (
        row.source != "cninfo"
        or row.announcement_id != aid
        or row.stock_code != symbol[:6]
        or row.announcement_time.astimezone(CN).date().isoformat() != day
        or REVISION.search(row.announcement_title)
        or available(row, CUTOFF) != "extraction_timestamp_present"
    ):
        raise ValueError("unreviewed_version")
    status, path = physical(row, _DEFAULT_PDF_DIR)
    if status != "online" or path.stat().st_size > 2 * 1024**2:
        raise ValueError("missing_or_large")
    stats, pages = describe_pdf(path)
    if stats["sha256"] != digest or stats["no_text"] or stats["unreadable"] or stats["repaired"]:
        raise ValueError("original_changed")
    return {
        "id": aid,
        "disclosed": day,
        "stored_year": row.fiscal_year,
        "pages": len(pages),
        "header_pages": [pl, cf],
        "unaudited_cny_q1_2026_vs_2025": extract(pages, pl, cf),
    }


def audit():
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout='6s'"))
        db.execute(text("SET LOCAL lock_timeout='1s'"))
        rows = list(
            db.scalars(
                select(Filing)
                .where(
                    Filing.ts_code.in_(Q1),
                    Filing.is_periodic.is_(True),
                    Filing.announcement_time >= datetime(2026, 1, 1, tzinfo=CN),
                )
                .options(defer(Filing.extracted_text), defer(Filing.raw_payload))
                .limit(81)
            )
        )
        if len(rows) > 80:
            raise ValueError("catalogue_limit")
        annual = {s["symbol"]: compare_company(db, s).get("issue", "matched") for s in SAMPLES}
        db.expunge_all()
    facts = {}
    for symbol in Q1:
        try:
            facts[symbol] = inspect(rows, symbol)
        except (OSError, ValueError) as exc:
            facts[symbol] = {"review": str(exc) if isinstance(exc, ValueError) else "io_error"}
    clocks = {}
    for aid in ("1225534170", "1225633147"):
        row = next((r for r in rows if r.ts_code == "688200.SH" and r.announcement_id == aid), None)
        clocks[aid] = (
            {"missing": True}
            if not row
            else {
                "at_sep1_close": available(row, datetime(2026, 9, 1, 23, 59, 59, tzinfo=CN)),
                "at_cutoff": available(row, CUTOFF),
                "pdf_now": physical(row, _DEFAULT_PDF_DIR)[0],
                "created": row.created_at.astimezone(CN),
            }
        )
    return {
        "checked": datetime.now(CN),
        "cutoff": CUTOFF,
        "annual_original_now": annual,
        "q1": facts,
        "huafeng": clocks,
        "post_cutoff_disclosures": sum(r.announcement_time > CUTOFF for r in rows),
    }


TAIL_IDS = (13988, 176227, 562727, 562742, 562743)


def tail_candidate(old, pages):
    """Retain only a digest and page locators, not a second body."""
    full = "\n".join(pages).strip()
    if len(old) != 200_000 or len(full) <= len(old) or not full.startswith(old):
        raise ValueError("changed_or_not_a_cut")
    if any(not p.strip() for p in pages):
        raise ValueError("empty_page")
    offset = -len(pages[0]) + len(pages[0].lstrip())
    for n, page in enumerate(pages, 1):
        offset += len(page)
        if offset > len(old):
            break
        offset += 1
    return {
        "missing": len(full) - len(old),
        "first_affected_page": n,
        "pages": len(pages),
        "last_page_nonempty": bool(pages[-1].strip()),
        "candidate_sha256": sha(full.encode()),
        "possible_cash_headers": [
            i
            for i, p in enumerate(pages, 1)
            if "合并现金流量表" in "".join(p.split()) and "人民币" in p
        ],
    }


def tail_audit():
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout='6s'"))
        db.execute(text("SET LOCAL lock_timeout='1s'"))
        rows = {
            row.id: row
            for row in db.scalars(
                select(Filing)
                .where(
                    Filing.id.in_(TAIL_IDS),
                    Filing.is_periodic.is_(True),
                    Filing.extracted_format == "text",
                )
                .options(defer(Filing.raw_payload))
            )
        }
        db.expunge_all()
    output = {}
    for rid in TAIL_IDS:
        row = rows.get(rid)
        try:
            if not row or REVISION.search(row.announcement_title):
                raise ValueError("missing_or_revision")
            status, path = physical(row, _DEFAULT_PDF_DIR)
            if status != "online" or path.stat().st_size > 6 * 1024**2:
                raise ValueError("missing_or_large")
            stats, pages = describe_pdf(path)
            if stats["unreadable"] or stats["repaired"] or row.file_size != stats["bytes"]:
                raise ValueError("integrity_review")
            output[rid] = tail_candidate(row.extracted_text or "", pages) | {
                "announcement": row.announcement_id,
                "original_sha256": stats["sha256"],
                "sparse": stats["sparse"],
                "engine": stats["page_engine"],
            }
        except (OSError, ValueError) as exc:
            output[rid] = {"review": str(exc) if isinstance(exc, ValueError) else "io_error"}
    return {
        "checked": datetime.now(CN),
        "tails": output,
        "cold_verified": False,
        "release_allowed": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tails", action="store_true")
    result = tail_audit() if parser.parse_args().tails else audit()
    print(json.dumps(result, default=str, ensure_ascii=False))
