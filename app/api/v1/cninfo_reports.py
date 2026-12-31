"""Cninfo periodic report API endpoints.

Authenticated endpoints:

    GET    /cninfo-reports                       — paginated list
    GET    /cninfo-reports/coverage              — coverage summary
    GET    /cninfo-reports/changes               — compare two fiscal periods
    GET    /cninfo-reports/peers                 — audited annual comparison
    GET    /cninfo-reports/peers/liquor-updates  — public filing leads for the liquor cohort
    GET    /cninfo-reports/{id}/evidence         — indexed search
    GET    /cninfo-reports/{id}                  — single report + preview
    GET    /cninfo-reports/{id}/download         — admin-only PDF download
    POST   /cninfo-reports/refresh               — admin-only manual refresh
"""

import logging
import os
from datetime import date
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.core.database import SessionLocal
from app.core.redis_client import get_redis_client, redis_lock
from app.data.pipelines.cninfo_reports import CninfoReportsPipeline
from app.schemas.auth import UserResponse
from app.schemas.cninfo_report import (
    CninfoReportCoverage,
    CninfoReportDetail,
    CninfoReportListResponse,
)
from app.services.cninfo_report_service import CninfoReportService
from app.services.filing_changes import FilingChanges, Period, Topic, compare_filings

logger = logging.getLogger(__name__)

router = APIRouter(
    tags=["CNINFO Reports"],
    dependencies=[Depends(get_current_user)],
)


def get_cninfo_report_service(db: Session = Depends(get_db)) -> CninfoReportService:
    """Provide a CninfoReportService instance with a DB session."""
    return CninfoReportService(db)


@router.get("", response_model=CninfoReportListResponse)
def list_cninfo_reports(
    ts_code: str | None = None,
    fiscal_year: int | None = None,
    fiscal_quarter: int | None = Query(None, ge=1, le=4),
    adjunct_type: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    has_text: bool | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    service: CninfoReportService = Depends(get_cninfo_report_service),
) -> CninfoReportListResponse:
    """Return a paginated list of cninfo periodic reports."""
    return service.list_reports(
        ts_code=ts_code,
        fiscal_year=fiscal_year,
        fiscal_quarter=fiscal_quarter,
        adjunct_type=adjunct_type,
        start_date=start_date,
        end_date=end_date,
        has_text=has_text,
        page=page,
        page_size=page_size,
    )


@router.get("/coverage", response_model=CninfoReportCoverage)
def get_cninfo_coverage(
    service: CninfoReportService = Depends(get_cninfo_report_service),
) -> CninfoReportCoverage:
    """Return coverage summary (totals + breakdowns)."""
    return service.get_coverage()


@router.get("/changes")
def get_filing_changes(
    ts_code: str = Query(pattern=r"^[0-9]{6}\.(SH|SZ|BJ)$"),
    adjunct_type: Period = "annual",
    previous_id: int | None = Query(None, ge=1),
    current_id: int | None = Query(None, ge=1),
    topic: Topic = "all",
    keyword: str = Query("", max_length=48),
    db: Session = Depends(get_db),
) -> FilingChanges:
    """Compare two versions from one instrument and one periodic report category."""
    try:
        return compare_filings(db, ts_code, adjunct_type, previous_id, current_id, topic, keyword)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/peers")
def filing_peers(db: Session = Depends(get_db), cohort: Literal["liquor","auto"]="liquor"):
    """Frozen annual sample. No model, upstream calls or writes."""
    from app.services.filing_peers import peer_snapshot

    return peer_snapshot(db, cohort)


@router.get("/peers/liquor-updates")
def get_liquor_updates(db: Session = Depends(get_db)):
    """Refresh public evidence only. No case, user data or private verdicts."""
    from app.services.liquor_updates import liquor_updates

    return liquor_updates(db)


@router.get("/{report_id}", response_model=CninfoReportDetail)
def get_cninfo_report(
    report_id: int,
    service: CninfoReportService = Depends(get_cninfo_report_service),
) -> CninfoReportDetail:
    """Return a single report with extracted-text preview."""
    report = service.get_report(report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="Cninfo report not found")
    return report


@router.get("/{report_id}/evidence")
def find_evidence(
    report_id: int,
    q: str = Query(..., min_length=2, max_length=64),
    service: CninfoReportService = Depends(get_cninfo_report_service),
):
    """Read stored text only. Never download or parse PDFs during browsing."""
    if len(q.strip()) < 2:
        raise HTTPException(422, "请输入至少两个字符")
    results = service.search_pages(report_id, q)
    if results is None:
        raise HTTPException(404, "未找到报告")
    return results


@router.get("/{report_id}/download")
def download_cninfo_report(
    report_id: int,
    _admin: UserResponse = Depends(
        __import__("app.api.deps", fromlist=["require_admin"]).require_admin
    ),
    service: CninfoReportService = Depends(get_cninfo_report_service),
) -> FileResponse:
    """Download the PDF for one report (admin only).

    Streams the file from local storage.  If the PDF has not been
    downloaded yet, the service is asked to fetch it on the spot.
    """
    report = service.get_report(report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="Cninfo report not found")

    file_path = report.get("file_path")
    info = report.get("evidence", {})
    if file_path and info.get("pdf") != "online":
        raise HTTPException(410, "原件需要核验，请勿覆盖或自动重新下载")
    if not file_path and info.get("has_text"):
        raise HTTPException(409, "历史文本未关联原件，须核对版本后恢复")
    if not file_path:
        if report.get("source", "cninfo") != "cninfo" or os.getenv("CNINFO_PAUSED") in (
            "1",
            "true",
        ):
            raise HTTPException(409, "该报告仅有目录，正文尚未完成核验")
        # Lazy download on first request.
        path = service.download_pdf(report_id)
        if path is None:
            raise HTTPException(
                status_code=502,
                detail="Failed to download PDF from cninfo",
            )
        file_path = str(path)

    path_obj = Path(file_path)
    if not path_obj.exists():
        raise HTTPException(status_code=410, detail="PDF file missing on disk")

    return FileResponse(
        path=str(path_obj),
        media_type="application/pdf",
        filename=path_obj.name,
    )


@router.post("/refresh", status_code=202)
def refresh_cninfo_reports(
    _admin: UserResponse = Depends(
        __import__("app.api.deps", fromlist=["require_admin"]).require_admin
    ),
) -> dict[str, str]:
    """Manually trigger a cninfo refresh (admin only)."""
    if os.getenv("DISCLOSURE_GUARDS") == "1":
        from app.tasks.cninfo import refresh_disclosures

        client = get_redis_client()
        key = "filings:v1:manual"
        if not client.set(key, "queued", ex=600, nx=True):
            raise HTTPException(409, "近期已提交补全任务，请稍后查看")
        try:
            refresh_disclosures.apply_async(kwargs={"history": True}, expires=600)
        except Exception as exc:
            client.delete(key)
            raise HTTPException(503, "报告补全任务未能入队") from exc
        return {"status": "queued"}
    with redis_lock("cninfo_reports_refresh", expire_seconds=3600) as acquired:
        if not acquired:
            raise HTTPException(
                status_code=409,
                detail="Cninfo refresh already in progress",
            )
        db = SessionLocal()
        try:
            pipeline = CninfoReportsPipeline(db)
            result = pipeline.run_with_retry(max_attempts=1)
            if not result.success:
                raise HTTPException(
                    status_code=500,
                    detail=f"Cninfo refresh failed: {result.error}",
                )
            return {
                "status": "ok",
                "records": str(result.records),
            }
        finally:
            db.close()
