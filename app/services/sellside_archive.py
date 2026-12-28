"""Offline, explicit single-document import and private page lookup."""

import hashlib
import json
import re
import subprocess
import sys
import tempfile
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, PositiveInt
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.research_report import ResearchReport, ResearchReportCopy
from app.models.user import User

MAX_BYTES = 8 * 1024**2


class Permit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    owner_id: PositiveInt
    report_id: PositiveInt
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    source_ref: str = Field(pattern=r"^[A-Za-z0-9._:-]{1,128}$")
    license_ref: str = Field(pattern=r"^[A-Za-z0-9._:-]{1,128}$")
    version: str = Field(pattern=r"^[A-Za-z0-9._:-]{1,64}$")
    publish_date: str = Field(pattern=r"^\d{4}-\d\d-\d\d$")
    permanent_private_storage: bool


def _normalized(text: str) -> str:
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text).casefold())


def extract(raw: bytes) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        result = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).with_name("sellside_extract.py").resolve())],
            input=raw,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=tmp,
            env={"HOME": tmp},
            timeout=25,
            check=True,
        )
    return json.loads(result.stdout)


def import_copy(db: Session, permit: Permit, raw: bytes, *, apply: bool = False) -> dict:
    if not permit.permanent_private_storage:
        raise ValueError("missing permanent storage authorization")
    if not 0 < len(raw) <= MAX_BYTES or hashlib.sha256(raw).hexdigest() != permit.sha256:
        raise ValueError("size or digest mismatch")
    owner = db.get(User, permit.owner_id)
    report = db.get(ResearchReport, permit.report_id)
    if (
        not owner
        or not owner.is_active
        or not report
        or report.publish_date.isoformat() != permit.publish_date
    ):
        raise ValueError("unverified owner, report or publication date")
    prior = db.scalar(
        select(ResearchReportCopy).filter_by(
            owner_id=owner.id, report_id=report.id, sha256=permit.sha256
        )
    )
    if prior:
        return {"state": "revoked" if prior.revoked_at else "existing", "copy_id": prior.id}
    extracted = extract(raw)
    pages = extracted["pages"]
    text = unicodedata.normalize("NFKC", " ".join(pages[:2]))
    front = _normalized(text)
    keys = [report.title, report.org_name]
    day = report.publish_date
    stamp = rf"(?<![0-9]){day.year}[-./年]0?{day.month}[-./月]0?{day.day}(?![0-9])"
    code = re.escape(report.ts_code.split(".")[0])
    if not (
        all(_normalized(k) and _normalized(k) in front for k in keys)
        and re.search(rf"(?<![0-9A-Za-z]){code}(?![0-9A-Za-z])", text, re.IGNORECASE)
        and re.search(stamp, re.sub(r"\s+", "", text))
    ):
        raise ValueError("title, date, institution or security code mismatch")
    blank = sum(not p for p in pages)
    status = {"state": "dry_run", "page_count": len(pages), "blank_count": blank}
    if apply:
        copy = ResearchReportCopy(
            owner_id=owner.id,
            report_id=report.id,
            sha256=permit.sha256,
            source_ref=permit.source_ref,
            license_ref=permit.license_ref,
            version=permit.version,
            extractor=extracted["extractor"],
            file_bytes=raw,
            pages=pages,
            page_count=len(pages),
            blank_count=blank,
        )
        db.add(copy)
        db.flush()
        status.update(state="stored", copy_id=copy.id)
        db.commit()
    return status


def private_copy(db: Session, report_id: int, owner_id: int, copy_id: int | None = None):
    query = select(ResearchReportCopy).where(
        ResearchReportCopy.report_id == report_id,
        ResearchReportCopy.owner_id == owner_id,
        ResearchReportCopy.revoked_at.is_(None),
    )
    if copy_id is not None:
        query = query.where(ResearchReportCopy.id == copy_id)
    return db.scalar(query.order_by(ResearchReportCopy.id.desc()).limit(1))


def revoke(db: Session, permit: Permit, *, apply: bool = False) -> dict:
    row = db.scalar(
        select(ResearchReportCopy).filter_by(
            owner_id=permit.owner_id,
            report_id=permit.report_id,
            sha256=permit.sha256,
            source_ref=permit.source_ref,
            version=permit.version,
            license_ref=permit.license_ref,
        )
    )
    if not row:
        raise ValueError("no such copy")
    if apply and not row.revoked_at:
        row.revoked_at = datetime.now(UTC)
        db.commit()
    return {"state": "revoked" if row.revoked_at else "dry_run", "copy_id": row.id}
