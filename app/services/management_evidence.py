"""Ground management targets in versioned, bounded, already ingested filings."""

import re
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.models.cninfo_report import CninfoReport as Filing
from app.services.filing_changes import Version, _body, _source_url, title_year

_LOCAL = ZoneInfo("Asia/Shanghai")
_INTENT = re.compile(
    r"力争|争取实现|拟(?:实现|完成|新增|达成|投产)|计划(?:于|实现|完成|新增|投产|提升|降低)"
    r"|经营目标|奋斗目标|主要目标|目标(?:是|为|达到)|预计(?:于|实现|完成|新增|达到|投产)"
    r"|将(?:于.{0,20}(?:投产|开工|交付|竣工)|实现|完成|新增|达到|投产)|承诺(?:在|于|不晚于|实现|完成)|确保.{0,14}(?:增长|达成|投产)"
)
_EXCLUDE = re.compile(
    r"不构成|并非|风险提示|会计师|审计|重大错报|内部控制|公允价值|股份锁定|未履行承诺"
    r"|确认收入|到期|递延|减值测试|信用风险|我国|全国|行业预计|市场预计|合理保证|会计政策|全球|股东承诺|截至报告|上年目标|年初规划|国务院|据.{0,15}预测|行业预测|第三方机构|已完成|已实现"
)
_UNIT = re.compile(r"\d[\d,.]*\s*(?:%|％|亿元|万元|亿|万|吨|台|套|家|个|座|gwh|gw|倍|个百分点)")
_METRICS = (
    "营业总收入",
    "营业收入",
    "净利润",
    "经营活动产生的现金流量净额",
    "经营现金流",
    "固定资产投资",
    "资本开支",
    "研发投入",
    "销售收入",
    "海外收入",
    "产能",
    "产量",
    "销量",
    "交付",
    "毛利率",
    "收入",
    "增长",
    "投产",
    "客户",
    "回款",
    "门店",
    "投资",
    "订单",
)
_PROGRESS = re.compile(
    "同比|较上年|实际|完成|实现|达成|投产|交付|延期|减少|终止|调整|下降|下调|未达"
)


def compact(text: str) -> str:
    return re.sub(r"[\s*]", "", text).casefold()


class EvidenceVersion(Version):
    kind: str


_QUARTER = {"q1": 1, "semi": 2, "q3": 3, "annual": 4}


def follows(v: EvidenceVersion, target: dict) -> bool:
    return (
        v.published.isoformat() > target["published"]
        and v.id != target["id"]
        and (v.fiscal_year, _QUARTER[v.kind]) > (target["fiscal_year"], _QUARTER[target["kind"]])
    )


def by_symbol(db: Session, symbols: set[str]) -> dict[str, list[EvidenceVersion]]:
    """Fetch only metadata for the whole private queue, never the PDF payloads."""
    if not symbols:
        return {}
    rows = (
        db.query(
            Filing.ts_code,
            Filing.id,
            Filing.adjunct_type,
            Filing.announcement_id,
            Filing.announcement_time,
            Filing.announcement_title,
            Filing.extraction_status,
            Filing.adjunct_url,
        )
        .filter(
            Filing.ts_code.in_(symbols),
            Filing.is_periodic.is_(True),
            Filing.announcement_time <= datetime.now(UTC),
        )
        .order_by(Filing.announcement_time.desc(), Filing.id.desc())
    )
    result = {symbol: [] for symbol in symbols}
    for row in rows:
        items = result[row.ts_code]
        if len(items) >= 100:
            continue
        year = title_year(row.announcement_title, row.adjunct_type)
        if not year:
            continue
        stamp = row.announcement_time
        if not stamp.tzinfo:
            stamp = stamp.replace(tzinfo=UTC)
        items.append(
            EvidenceVersion(
                kind=row.adjunct_type,
                id=row.id,
                title=row.announcement_title,
                announcement_id=row.announcement_id,
                fiscal_year=year,
                published=stamp.astimezone(_LOCAL).date(),
                source_url=_source_url(row.adjunct_url),
                extraction_status=row.extraction_status,
            )
        )
    return result


def versions(db: Session, symbol: str):
    return by_symbol(db, {symbol})[symbol]


def _source(version):
    return version.model_dump(mode="json", exclude={"extraction_status"})


def _candidate(text: str) -> bool:
    return bool(
        len(text) >= 10
        and _INTENT.search(text)
        and not _EXCLUDE.search(text)
        and (_suggest(text) or _UNIT.search(text))
    )


def _rank(text: str) -> int:
    return (
        4 * bool(_UNIT.search(text))
        + 2 * bool(re.search(r"20\d\d年|本年度|明年|未来", text))
        + bool(_PROGRESS.search(text))
    )


def _suggest(text: str) -> str:
    return next((metric for metric in _METRICS if metric in text), "")


def collect(db: Session, symbol: str, *, report_id=None, target=None, keyword=""):
    """A match is an excerpt for human review, never a completion judgement."""
    options = versions(db, symbol)
    if target:
        # A same-day amendment or a backfill for an earlier fiscal period is not outcome evidence.
        options = [v for v in options if follows(v, target)]
        keyword = target["keyword"]
    needle = compact(keyword)
    if report_id is not None:
        selected = [v for v in options if v.id == report_id]
        if not selected:
            raise ValueError("所选报告不属于该标的的可用版本")
    else:
        selected = options[:4]
    groups = []
    for v in selected:
        source, sentences = _body(db, v)
        hits = []
        for line in sentences.values():
            text = compact(line)
            if (needle and needle not in text) or (not target and not _candidate(text)):
                continue
            hits.append(line)
        hits.sort(key=lambda s: _rank(compact(s)), reverse=True)
        groups.append(
            {
                **_source(v),
                "has_text": source.has_text,
                "limited": source.limited,
                "count": len(hits),
                "lines": [
                    {"quote": line, "suggestion": _suggest(compact(line))} for line in hits[:8]
                ],
            }
        )
    return {"groups": groups, "versions": [_source(v) for v in options]}


def snapshot(db: Session, symbol: str, ref, target=None):
    """Re-read authoritative metadata and exact excerpt at the time of saving."""
    version = next((v for v in versions(db, symbol) if v.id == ref.report_id), None)
    if not version:
        raise ValueError("找不到该标的对应的报告版本")
    if target and not follows(version, target):
        raise ValueError("核对证据的披露日和报告期均须晚于目标原文")
    source, sentences = _body(db, version)
    if ref.quote not in sentences.values():
        raise ValueError("原文已变化或未核实，请刷新后重新选取")
    text = compact(ref.quote)
    keyword = target["keyword"] if target else ref.keyword
    if len(compact(keyword)) < 2 or compact(keyword) not in text:
        raise ValueError("请使用原文里连续出现的关键词，至少两个字符")
    if not target and not _candidate(text):
        raise ValueError("请选取带有目标或计划表述的原文")
    return {**_source(version), "quote": ref.quote, "keyword": keyword, "limited": source.limited}
