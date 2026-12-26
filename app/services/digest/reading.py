"""Read-only companions for a published digest. No model or network calls."""

import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.digest import DailyDigest
from app.models.etf import ETFInfo
from app.services.digest.collector import SHANGHAI
from app.services.news._model_loader import NewsArticle

# Both the chapter and the contemporary headline must mention the same topic.
_TOPICS = (
    "逆回购",
    "美联储",
    "降准",
    "政策利率",
    "非农就业",
    "通胀数据",
    "欧央行",
    "纳斯达克",
    "道琼斯",
    "标普500",
    "原油价格",
    "比特币",
    "以太坊",
    "沪深主力",
    "主力资金",
    "融资余额",
    "北向资金",
    "数据安全",
    "软件开发",
    "稀土",
    "人形机器人",
    "半导体设备",
    "红利低波",
    "关税",
    "存款利率",
)
_CODE = re.compile(r"(?<![\w.])([A-Z0-9]+(?:\.[A-Z])?\.(?:SH|SZ|BJ|US|HK|T|JP))(?![A-Za-z0-9.])")
_CITED = re.compile(r"\]\(/news/(\d{1,16})\)")


def _timestamp(value) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return dt.astimezone(UTC) if dt.tzinfo else None


def digest_reading(db: Session, report: DailyDigest) -> dict:
    """Return compact references, bound to the stored issue and its original window."""
    meta = report.data_snapshot_json or {}
    result = {"id": report.id, "report_date": report.report_date, "sections": []}
    if report.status not in {"success", "partial"} or not report.content_md:
        return result
    parts = re.split(r"(?m)^##[ \t]+", report.content_md)[1:25]
    failed = {s.get("title") for s in report.sections_json or [] if s.get("status") == "failed"}
    parts = ["" if part.split("\n", 1)[0].strip() in failed else part for part in parts]
    if not any(parts):
        return result
    codes = {code for part in parts for code in _CODE.findall(part)}
    listed = (
        set(db.scalars(select(ETFInfo.code).where(ETFInfo.code.in_(sorted(codes)[:80]))))
        if codes
        else set()
    )
    start, end = (_timestamp(meta.get(k)) for k in ("window_start", "window_end"))
    snapshot = _timestamp(meta.get("snapshot_at")) or _timestamp(report.finished_at)
    articles = []
    refs = {int(m) for part in parts for m in _CITED.findall(part)}
    topics = [t for t in _TOPICS if any(t in part for part in parts)]
    if (
        start
        and end
        and snapshot
        and start < end <= snapshot
        and end - start <= timedelta(days=1)
        and end.astimezone(SHANGHAI).date() == report.report_date
        and (refs or topics)
    ):
        # No translations, derived scores or summaries added after publication.
        query = select(
            NewsArticle.id, NewsArticle.source, NewsArticle.title, NewsArticle.published_at
        ).where(
            NewsArticle.published_at >= start.replace(tzinfo=None),
            NewsArticle.published_at < end.replace(tzinfo=None),
            NewsArticle.fetched_at <= snapshot.replace(tzinfo=None),
        )
        if refs:
            articles.extend(db.execute(query.where(NewsArticle.id.in_(sorted(refs)[:60]))))
        if topics:
            articles.extend(
                db.execute(
                    query.where(
                        NewsArticle.duplicate_of.is_(None),
                        NewsArticle.fetched_at < end.replace(tzinfo=None),
                        or_(*(NewsArticle.title.contains(topic) for topic in topics)),
                    )
                    .order_by(NewsArticle.published_at.desc(), NewsArticle.id.desc())
                    .limit(250)
                )
            )
    for part in parts:
        cited = {int(m) for m in _CITED.findall(part)}
        cards = []
        seen = set()
        for row in articles:
            if not row.title or row.title in seen:
                continue
            direct = row.id in cited
            matches = [t for t in topics if t in row.title and t in part]
            if not direct and not matches:
                continue
            seen.add(row.title)
            cards.append(
                {
                    "id": row.id,
                    "title": row.title[:260],
                    "source": row.source,
                    "published_at": row.published_at.replace(tzinfo=UTC),
                    "cited": direct,
                    "topics": matches,
                }
            )
        cards.sort(key=lambda x: (x["cited"], len(x["topics"]), x["published_at"]), reverse=True)
        # Group contextual matches by topic. Never drop a citation to diversify.
        chosen = []
        shown_topics = set()
        for card in cards:
            if card["cited"] or set(card["topics"]) - shown_topics:
                chosen.append(card)
                if not card["cited"]:
                    shown_topics.update(card["topics"])
        result["sections"].append(
            {
                "news": chosen[:3],
                "codes": list(dict.fromkeys(c for c in _CODE.findall(part) if c in listed))[:8],
                "unavailable": len(cited - {c["id"] for c in cards}),
            }
        )
    return result
