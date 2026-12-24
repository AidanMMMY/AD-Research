"""Bounded, read-only comparison of CNINFO extracts. Never fetch a PDF here."""

import re
from collections import Counter
from datetime import UTC, date
from itertools import zip_longest
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.data.providers.exchange_provider import exchange_pdf_url
from app.models.cninfo_report import CninfoReport
from app.services.cninfo_report_service import _MAX_MD_LEN, _MAX_TEXT_LEN

Period = Literal["annual", "semi", "q1", "q3"]
Topic = Literal["all", "risk", "operations", "finance", "numbers", "before", "after"]
_PERIOD = {
    "annual": r"年(?:年度|度)?报告|年报",
    "semi": r"年?半年度?报告|年?半年报",
    "q1": r"年?第?[一1]季度?报告|年?一季报",
    "q3": r"年?第?[三3]季度?报告|年?三季报",
}
_TOPICS = {
    "risk": re.compile("风险|诉讼|违约|减值|处罚|不确定|亏损|担保"),
    "operations": re.compile("产能|客户|订单|产量|销量|供应商|研发|海外|市场份额"),
    "finance": re.compile("收入|利润|毛利|净利|现金流|负债|费用|营收|成本"),
}
_NUMBER = re.compile(r"[+-]?\d[\d,]*(?:\.\d+)?")
_CHAR_LIMIT = 500_000
_SENTENCE_LIMIT = 20_000
_VERSION_LIMIT = 100
_CHANGE_LIMIT = 60


class Version(BaseModel):
    id: int
    fiscal_year: int
    title: str
    announcement_id: str
    published: date
    source_url: str | None
    extraction_status: str


class Source(Version):
    text_length: int
    limited: bool
    has_text: bool


class Change(BaseModel):
    kind: Literal["before", "after", "numbers"]
    before: str | None = None
    after: str | None = None


class FilingChanges(BaseModel):
    ts_code: str
    adjunct_type: Period
    versions: list[Version]
    current: Source | None = None
    previous: Source | None = None
    status: Literal["insufficient", "missing_text", "compared"] = "insufficient"
    changes: list[Change] = []
    total: int = 0


def _source_url(path: str) -> str | None:
    if re.fullmatch(
        r"https://(?:pdf\.dfcfw\.com/pdf/H2_AN[0-9]{12,21}_1\.pdf|file\.finance\.sina\.com\.cn/[0-9.:]+/MRGG/CNSE(?:SH|SZ)_STOCK/[0-9/-]+\.PDF)",
        path,
        re.I,
    ):
        return path
    match = re.fullmatch(
        r"(?:https?://static\.cninfo\.com\.cn/|/)?(finalpage/[0-9-]+/[\w-]+\.pdf)",
        path,
        re.I,
    )
    return f"https://static.cninfo.com.cn/{match[1]}" if match else exchange_pdf_url(path)


def title_year(text: str, period: str) -> int | None:
    if period not in _PERIOD:
        return None
    pattern = re.compile(
        r"((?:19|20)\d{2})(?:"
        + _PERIOD[period]
        + r")(?:全文)?(?:[（(]?(?:修订|更新|更正|修正|补充).*?[）)]?)?$"
    )
    title = re.sub(r"\s|<[^>]*>", "", text)
    # Some exchanges wrap the full title or publish a filename as the title.
    wrapper = re.fullmatch(r"《([^《》]+)》|公告20[0-9]{2}-[0-9]+（([^（）]+)）", title)
    if wrapper:
        title = wrapper[1] or wrapper[2]
    title = re.sub(r"(?<=\d)_(?=第?[一三13]季|半年|年度)", "", title)
    match = pattern.search(title)
    if not match or re.search("摘要|英文|公告|说明|意见|提示|取消", title):
        return None
    return int(match[1])


def _versions(db: Session, code: str, period: Period) -> list[Version]:
    # Ingestion infers the fiscal year from publication time. Later revisions
    # can therefore be misdated. Only use titles with a verifiable period.
    report = CninfoReport
    rows = db.execute(
        select(
            report.id,
            report.announcement_title,
            report.announcement_id,
            report.announcement_time,
            report.adjunct_url,
            report.extraction_status,
        )
        .where(report.ts_code == code, report.adjunct_type == period, report.is_periodic.is_(True))
        .order_by(report.announcement_time.desc(), report.id.desc())
        .limit(_VERSION_LIMIT)
    )
    versions = []
    for row in rows:
        year = title_year(row.announcement_title, period)
        if year is None:
            continue
        stamp = row.announcement_time
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=UTC)
        versions.append(
            Version(
                id=row.id,
                title=row.announcement_title,
                announcement_id=row.announcement_id,
                fiscal_year=year,
                published=stamp.astimezone(ZoneInfo("Asia/Shanghai")).date(),
                source_url=_source_url(row.adjunct_url),
                extraction_status=row.extraction_status,
            )
        )
    return sorted(versions, key=lambda v: v.fiscal_year, reverse=True)


def _body(db: Session, version: Version) -> tuple[Source, dict[str, str]]:
    column = CninfoReport.extracted_text
    size, text, fmt = db.execute(
        select(
            func.length(column), func.substr(column, 1, _CHAR_LIMIT), CninfoReport.extracted_format
        ).where(CninfoReport.id == version.id)
    ).one()
    size = size or 0
    text = (text or "").strip() if version.extraction_status == "extracted" else ""
    limited = size > _CHAR_LIMIT or size >= (_MAX_MD_LEN if fmt == "md" else _MAX_TEXT_LEN)
    if limited:
        # The final fragment can end in the middle of a number or sentence.
        boundary = max(text.rfind(c) for c in "。！？；\r\n")
        text = text[: boundary + 1]
    sentences = _sentences(text)
    return Source(
        **version.model_dump(),
        has_text=bool(sentences),
        text_length=size,
        limited=limited or len(sentences) >= _SENTENCE_LIMIT,
    ), sentences


def _sentences(text: str) -> dict[str, str]:
    # Preserve original wording for evidence. Ignore whitespace for matching.
    sentences = {}
    for match in re.finditer(r"[^。！？；\n\r]+[。！？；]?", text):
        sentence = match[0].strip()
        if 4 <= len(sentence) <= 320 and re.search("[一-龥]", sentence):
            # A renumbered list entry is not a change to a financial figure.
            # Normalize the key only. Preserve the original excerpt and decimals.
            key = re.sub(r"\s+", "", sentence)
            key = re.sub(r"^(?:[（(][0-9]{1,3}[）)]|[0-9]{1,3}[、.．])(?=[一-龥])", "", key)
            sentences[key] = sentence
            if len(sentences) >= _SENTENCE_LIMIT:
                break
    return sentences


def _changes(
    old: dict[str, str], new: dict[str, str], topic: Topic, keyword: str = ""
) -> tuple[list[Change], int]:
    # Pair only unique numeric templates, keeping units and currencies intact.
    def templates(sentences: dict[str, str]) -> dict[str, str]:
        keys = {key: _NUMBER.sub("#", key) for key in sentences if _NUMBER.search(key)}
        counts = Counter(keys.values())
        return {form: key for key, form in keys.items() if counts[form] == 1}

    needle = re.sub(r"\s+", "", keyword).casefold()
    earlier, later = templates(old), templates(new)
    pairs = [(earlier[k], v) for k, v in later.items() if k in earlier and v not in old]
    used_old = {a for a, _ in pairs}
    used_new = {b for _, b in pairs}
    items = []
    total = 0

    def record(kind: Literal["before", "after", "numbers"], left: str | None, right: str | None):
        nonlocal total
        if topic in ("before", "after") and kind != topic:
            return
        if topic in _TOPICS and not _TOPICS[topic].search(right or left or ""):
            return
        if needle and not any(needle in part.casefold() for part in (left, right) if part):
            return
        total += 1
        if len(items) < _CHANGE_LIMIT:
            items.append(
                Change(
                    kind=kind,
                    before=old[left] if left else None,
                    after=new[right] if right else None,
                )
            )

    for left, right in pairs:
        record("numbers", left, right)
    if topic != "numbers":
        removed = (k for k in old if k not in new and k not in used_old)
        added = (k for k in new if k not in old and k not in used_new)
        for left, right in zip_longest(removed, added):
            if left:
                record("before", left, None)
            if right:
                record("after", None, right)
    return items, total


def compare_filings(
    db: Session,
    code: str,
    period: Period,
    previous_id: int | None,
    current_id: int | None,
    topic: Topic,
    keyword: str = "",
) -> FilingChanges:
    versions = _versions(db, code, period)
    result = FilingChanges(ts_code=code, adjunct_type=period, versions=versions)
    current = next((v for v in versions if current_id is None or v.id == current_id), None)
    previous = next(
        (
            v
            for v in versions
            if current
            and v.fiscal_year < current.fiscal_year
            and (previous_id is None or v.id == previous_id)
        ),
        None,
    )
    if (current_id and not current) or (previous_id and not previous):
        raise ValueError("请选择同一证券、同类报告的两个版本，基期财年须早于本期。")
    if current:
        result.current, after = _body(db, current)
        if previous:
            result.previous, before = _body(db, previous)
            if before and after:
                result.changes, result.total = _changes(before, after, topic, keyword)
                result.status = "compared"
            else:
                result.status = "missing_text"
    return result
