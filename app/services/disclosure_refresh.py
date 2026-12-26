"""Shared, bounded filing catalogue and a priority queue derived from current positions."""

import hashlib
import json
import logging
import os
import re
import shutil
import time
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.etl_log_helper import record_etl
from app.core.redis_client import get_redis_client, redis_lock
from app.data.providers import filing_mirrors as feeds
from app.data.providers.disclosure_http import PREFIX
from app.models.cninfo_report import CninfoReport as Report
from app.models.favorite import UserFavorite
from app.models.pool import ETFPools, PoolMember
from app.models.research_desk import ResearchCase
from app.models.trading import LiveTradePosition, PaperTradePosition
from app.services import filing_evidence as evidence
from app.services.cninfo_report_service import _DEFAULT_PDF_DIR

SH = ZoneInfo("Asia/Shanghai")
log = logging.getLogger(__name__)


def priorities(db):
    queries = [
        select(LiveTradePosition.instrument_code).where(LiveTradePosition.quantity > 0),
        select(ResearchCase.symbol).where(ResearchCase.archived.is_(False)),
        select(PaperTradePosition.instrument_code).where(PaperTradePosition.quantity > 0),
        select(UserFavorite.etf_code),
        select(PoolMember.etf_code)
        .join(ETFPools, ETFPools.id == PoolMember.pool_id)
        .where(PoolMember.removed_at.is_(None), ETFPools.deleted_at.is_(None)),
    ]
    result = {}
    for rank, query in enumerate(queries):
        for code in sorted(db.scalars(query)):
            if feeds.SYMBOL.fullmatch(code.upper()):
                result.setdefault(code.upper(), rank)
    return result


def periods(today):
    for y in range(today.year, today.year - 3, -1):
        for kind, m, d in [("annual", 12, 31), ("q3", 9, 30), ("semi", 6, 30), ("q1", 3, 31)]:
            end = date(y, m, d)
            if end < today:
                yield end, kind


def calendar(end, client):
    from app.data.providers.tushare_provider import TushareProvider

    key = PREFIX + "calendar:" + str(end)
    cache = client.get(key)
    if cache:
        return json.loads(cache)
    api = TushareProvider()._pro
    dates = {}
    for offset in range(0, 12000, 2000):
        df = api.disclosure_date(
            end_date=end.strftime("%Y%m%d"),
            limit=2000,
            offset=offset,
            fields="ts_code,end_date,pre_date,actual_date",
        )
        for r in df.itertuples():
            if str(r.end_date) != end.strftime("%Y%m%d"):
                continue
            for stamp in (r.actual_date, r.pre_date):
                if str(stamp).isdigit() and len(str(stamp)) == 8:
                    dates[r.ts_code] = str(stamp)
                    break
        if len(df) < 2000:
            break
        time.sleep(5)
    if dates:
        client.set(key, json.dumps(dates), ex=86400)
    return dates


def existing(db, code, year, kind):
    rows = db.scalars(
        select(Report).where(
            Report.ts_code == code,
            Report.adjunct_type == kind,
            Report.announcement_title.contains(str(year)),
            Report.is_periodic.is_(True),
        )
    ).all()
    return [row for row in rows if feeds.classify(row.announcement_title) == (year, kind, False)]


def store(db, item, content=None, body=None):
    """Never overwrite a verified version. Link a pending original only on exact date."""
    report = db.scalar(select(Report).where(Report.announcement_id == item.ident))
    if report is not None and (
        report.ts_code != item.code
        or feeds.classify(report.announcement_title) != (item.year, item.period, item.revised)
        or report.adjunct_type != item.period
    ):
        raise ValueError("conflicting filing id")
    if not report and not item.revised:
        rows = existing(db, item.code, item.year, item.period)
        if len(rows) > 1:
            raise ValueError("multiple originals")
        if rows:
            report = rows[0]
            if report.announcement_time.astimezone(SH).date() != item.published:
                raise ValueError("conflicting publication date")
    if report and (not content or report.extracted_text or report.file_path or report.md_path):
        return 0
    if not report:
        report = Report(
            ts_code=item.code,
            stock_code=item.code[:6],
            sec_code=item.code[:6],
            source=item.source,
            announcement_id=item.ident,
            announcement_title=item.title,
            announcement_time=datetime.combine(item.published, datetime.max.time(), SH).astimezone(
                UTC
            ),
            adjunct_url=item.url,
            adjunct_type=item.period,
            is_periodic=True,
            fiscal_year=item.year,
            fiscal_quarter=feeds.PERIODS[item.period][0],
            extraction_status="pending",
            raw_payload=json.dumps({"precision": "day", "revision": item.revised}),
        )
        db.add(report)
    if content and (not body or not body.strip() or len(body) > evidence.MAX_CHARS):
        raise ValueError("invalid extracted content")
    if content and body:
        if (
            _DEFAULT_PDF_DIR.exists()
            and shutil.disk_usage(_DEFAULT_PDF_DIR).free < evidence.RESERVE
        ):
            raise ValueError("disk reserve")
        digest = hashlib.sha256(content).hexdigest()
        info = json.loads(report.raw_payload or "{}")
        info["verified_copy"] = {
            "source": item.source,
            "id": item.ident,
            "url": item.url,
            "sha256": digest,
        }
        folder = _DEFAULT_PDF_DIR / "verified" / digest[:2]
        folder.mkdir(exist_ok=True, parents=True)
        dest = folder / (digest + ".pdf")
        if not dest.exists():
            with NamedTemporaryFile(dir=folder) as tmp:
                tmp.write(content)
                tmp.flush()
                os.fsync(tmp.fileno())
                try:
                    os.link(tmp.name, dest)
                except FileExistsError:
                    pass
        if (
            dest.is_symlink()
            or dest.stat().st_size != len(content)
            or evidence.sha(dest.read_bytes()) != digest
        ):
            raise ValueError("stored PDF identity mismatch")
        report.raw_payload = json.dumps(info, ensure_ascii=False)
        report.file_path = str(dest)
        report.file_size = len(content)
        report.extraction_status = "extracted"
        report.extracted_format = "text"
        report.extracted_text = body
        evidence.record_index(_DEFAULT_PDF_DIR, report, "PyMuPDF", acquired=info["verified_copy"])
        report.extracted_at = datetime.now(UTC)
    db.flush()
    return 1


def downloadable(item):
    return item.source == "eastmoney" and re.fullmatch(
        r"https://pdf\.dfcfw\.com/pdf/H2_AN[0-9]{12,21}_1\.pdf", item.url
    )


def acquire(code, end, kind, today, cached, client, stats):
    start = end + timedelta(days=1)
    finish = min(today, end + timedelta(days=180 if kind == "annual" else 100))
    exceptions = []
    for source in ("eastmoney", "sina"):
        try:
            if source == "eastmoney":
                if cached and downloadable(cached):
                    item = cached
                else:
                    matches = [
                        f
                        for page in feeds.east_pages(start, finish, code)
                        for f in page
                        if f.period == kind and f.year == end.year and not f.revised
                    ]
                    if not matches:
                        continue
                    if len(matches) > 1:
                        raise ValueError("ambiguous primary")
                    item = matches[0]
            else:
                item = feeds.sina_pdf(code, end.year, kind, start, finish)
                if not item:
                    continue
            stamp = PREFIX + "pdf:" + str(datetime.now(SH).date())
            if client.incr(stamp) > 30:
                stats["budget_exhausted"] = 1
                return None
            client.expire(stamp, 172800)
            pdf = feeds.get(source, item.url, pdf=True)
            text = feeds.verified_pdf(item, pdf)
            stats[source + "_verified"] += 1
            return item, pdf, text
        except (ValueError, KeyError, TypeError, OSError, AttributeError, OverflowError) as exc:
            stats[source + "_errors"] += 1
            exceptions.append(type(exc).__name__)
    if exceptions:
        raise ValueError("source validation failed")
    stats["not_found"] += 1
    return None


def schedule_jobs(today, rank, stamps, hour):
    # Pair the latest period with its prior-year equivalent before filling
    # intervening quarters, so the daily PDF budget yields usable comparisons.
    windows = list(periods(today))[:8]
    if hour == 17:
        windows.insert(1, windows.pop(4))
    # Rotate peers within a tier, never move a low-priority code ahead of holdings.
    ordered = []
    for tier in sorted(set(rank.values())):
        peers = sorted(code for code, value in rank.items() if value == tier)
        offset = today.toordinal() % len(peers)
        ordered.extend(peers[offset:] + peers[:offset])
    for index, (end, kind) in enumerate(windows):
        for code in ordered:
            tier = rank[code]
            stamp = stamps.get(code) if not index else None
            due = date.fromisoformat(stamp) if stamp else None
            if due and due > today:
                continue
            window = bool(due and (today - due).days <= 2)
            if not due and (today - end).days < (45 if kind == "annual" else 10):
                continue
            if hour != 17 and (not window or (hour == 7 and tier >= 3)):
                continue
            yield code, end, kind, window


@record_etl("cninfo_reports_daily", source="disclosures")
def refresh(*, history=False, max_checks=40):
    client = get_redis_client()
    now = datetime.now(SH)
    today = now.date()
    stats = Counter()
    begin = time.monotonic()
    with redis_lock("filing-refresh", expire_seconds=1550) as held:
        if not held:
            return {"skipped": True, "skip_reason": "already_running"}
        with SessionLocal() as db:
            rank = priorities(db)
        stats["priority"] = len(rank)
        end = next(periods(today))[0]
        try:
            stamps = calendar(end, client)
            stats["scheduled"] = len(stamps)
        except Exception as exc:
            stamps = {}
            stats["calendar_error"] = 1
            log.warning("calendar unavailable: %s", type(exc).__name__)
        jobs = list(schedule_jobs(today, rank, stamps, 17 if history else now.hour))
        if (
            not history
            and now.hour != 17
            and not jobs
            and today.month not in (1, 2, 3, 4, 7, 8, 10)
        ):
            return {"skipped": True, "skip_reason": "outside_window", "per_source": dict(stats)}
        try:
            for page in feeds.east_pages(today - timedelta(days=1), today):
                with SessionLocal() as db:
                    for item in page:
                        try:
                            stats["catalogue_new"] += store(db, item)
                        except ValueError:
                            stats["conflicts"] += 1
                    db.commit()
                stats["pages"] += 1
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            stats["directory_error"] = 1
            log.warning("market catalogue failed: %s", type(exc).__name__)
        for code, end, kind, window in jobs:
            if (
                time.monotonic() - begin > 1250
                or stats["budget_exhausted"]
                or stats["checked"] >= min(40, max_checks)
            ):
                break
            with SessionLocal() as db:
                matches = existing(db, code, end.year, kind)
                if len(matches) > 1:
                    stats["conflicts"] += 1
                    continue
                cached = None
                if matches:
                    row = matches[0]
                    physical, _ = evidence.physical(row, _DEFAULT_PDF_DIR)
                    if row.file_path and physical != "online":
                        stats["original_review"] += 1
                    elif not row.file_path and row.extracted_text:
                        stats["text_only"] += 1
                    if row.extracted_text:
                        stats["cached"] += 1
                        continue
                    if row.file_path or row.md_path:
                        stats["local_pending"] += 1
                        continue
                    cached = feeds.Filing(
                        code,
                        end.year,
                        kind,
                        row.announcement_title,
                        row.announcement_time.astimezone(SH).date(),
                        row.source,
                        row.announcement_id.removeprefix("eastmoney-"),
                        row.adjunct_url,
                    )
            if (
                _DEFAULT_PDF_DIR.exists()
                and shutil.disk_usage(_DEFAULT_PDF_DIR).free < evidence.RESERVE
            ):
                stats["disk_reserve"] = 1
                break
            if int(client.get(PREFIX + "pdf:" + str(today)) or 0) >= 30:
                stats["budget_exhausted"] = 1
                break
            check = f"{PREFIX}checked:{today}:{code}:{end}:{now.hour if window else 0}"
            if client.get(check):
                continue
            stats["checked"] += 1
            try:
                result = acquire(code, end, kind, today, cached, client, stats)
                if result:
                    with SessionLocal() as db:
                        written = store(db, *result)
                        db.commit()
                        stats["pdf_new"] += written
                client.set(check, 1, ex=90000)
            except ValueError:
                stats["unresolved"] += 1
        written = stats["catalogue_new"] + stats["pdf_new"]
        problems = sum(
            stats[k]
            for k in (
                "directory_error",
                "unresolved",
                "conflicts",
                "calendar_error",
                "disk_reserve",
                "original_review",
            )
        )
        return {
            "written": written,
            "failed": (-1 if not written and not stats["pages"] else problems),
            "per_source": dict(stats),
        }
