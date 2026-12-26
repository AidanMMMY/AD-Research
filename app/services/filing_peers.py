"""Read-only reviewed comparison; requests never download or parse an original."""

import hashlib
import json
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import defer

from app.models.cninfo_report import CninfoReport
from app.services.cninfo_report_service import _DEFAULT_PDF_DIR
from app.services.filing_changes import _source_url, title_year
from app.services.filing_evidence import REVISION, physical

CN = ZoneInfo("Asia/Shanghai")
CUTOFF = datetime(2026, 12, 26, 21, 29, tzinfo=CN)
SAMPLES = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))


AUTO = json.loads(Path(__file__).with_name("auto_peers.json").read_text())


def _verified(row, sample):
    state, path = physical(row, _DEFAULT_PDF_DIR)
    if state != "online":
        return False
    try:
        if path.stat().st_size != sample["size"]:
            return False
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest() == sample["sha256"]
    except OSError:
        return False


def _ratio(numerator, denominator):
    if denominator <= 0:
        return None
    return str((numerator * 100 / denominator).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def compare_company(db, sample):
    base = {"symbol": sample["symbol"], "name": sample["name"]}
    m = CninfoReport
    rows = db.scalars(
        select(m)
        .where(
            m.ts_code == sample["symbol"],
            m.announcement_time <= CUTOFF,
            m.announcement_title.contains("2025"),
            m.announcement_time >= datetime(2026, 1, 1, tzinfo=CN),
        )
        .options(defer(m.extracted_text), defer(m.raw_payload))
        .limit(101)
    ).all()
    versions = [
        r
        for r in rows
        if title_year(r.announcement_title, "annual") == 2025
        or (
            REVISION.search(r.announcement_title)
            and "年度报告" in r.announcement_title
            and "半年度" not in r.announcement_title
            and "英文" not in r.announcement_title
        )
    ]
    if not versions:
        return dict(**base, issue="目录未匹配")
    if len(rows) > 100 or len(versions) != 1:
        return dict(**base, issue="多个版本待核对")
    row = versions[0]
    instant = row.announcement_time
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=CN)
    if (
        row.announcement_id != sample["announcement"]
        or row.source != "cninfo"
        or row.stock_code != sample["symbol"][:6]
        or row.adjunct_type != "annual"
        or row.fiscal_year != 2025
        or not row.is_periodic
        or REVISION.search(row.announcement_title)
        or instant.astimezone(CN).date().isoformat() != sample["date"]
        or instant > CUTOFF
    ):
        return dict(**base, issue="来源、版本或时点待核对")
    if not _verified(row, sample):
        return dict(**base, issue="原件缺失或校验不符")
    cells = {}
    for key, cell in sample["cells"].items():
        now, prior = Decimal(cell["current"]), Decimal(cell["prior"])
        scale = sample.get("unit_multiplier",1)
        cells[key] = {**cell, "current": str(now*scale), "prior":str(prior*scale),
                      "growth":_ratio(now-prior,prior)}
    url = _source_url(row.adjunct_url or "")
    if url and not url.lower().endswith("/" + row.announcement_id + ".pdf"):
        url = None
    return sample | {
        "cells": cells,
        "report_id": row.id,
        "title": row.announcement_title,
        "source": row.source,
        "url": url,
        "margin": _ratio(
            Decimal(cells["operating"]["current"]), Decimal(cells["sales"]["current"])
        ),
    }


def peer_snapshot(db, cohort="liquor"):
    samples=AUTO if cohort=="auto" else SAMPLES
    return {
        "as_of": CUTOFF.isoformat(),
        "year": 2025,
        "scope": "合并",
        "currency": "CNY",
        "unit": "元",
        "companies": [compare_company(db, s) for s in samples],
    }
