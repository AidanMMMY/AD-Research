"""Compact, read-only dashboard selection. Title hints never become model ratings."""

import re
import unicodedata
from collections import Counter
from datetime import UTC, datetime, timedelta

from sqlalchemy import case, select
from sqlalchemy.orm import Session

from app.services.news._model_loader import NewsArticle, NewsArticleSymbol
from app.services.news.evidence import trusted_link
from app.services.news.reading_evidence import rated as verified_rating

_TITLE_RULES = (
    (
        "财报",
        re.compile(
            r"业绩(快报|预告|预增|预减)|净利润|归母净利|财报|季度营收|reports? (?:q[1-4] |quarterly )?(?:results|earnings)",
            re.I,
        ),
    ),
    (
        "公司行动",
        re.compile(
            r"股份回购|回购股份|权益分派|现金分红|拟收购|重大资产重组|要约收购|share repurchase|dividend (?:increase|cut)|agrees to acquire",
            re.I,
        ),
    ),
    (
        "监管",
        re.compile(
            r"立案调查|行政处罚|监管函|退市风险|停复牌|终止上市|delisting notice|sec charges", re.I
        ),
    ),
    (
        "宏观",
        re.compile(
            r"公开市场操作|存款准备金率|利率决议|贷款市场报价利率|逆回购操作|非农就业|消费者价格指数|interest rate decision|nonfarm payrolls",
            re.I,
        ),
    ),
)
_UNCONFIRMED = re.compile(r"传闻|网传|辟谣|假消息|小作文|[？?]|rumou?r", re.I)


def _hint(title: str) -> str | None:
    if _UNCONFIRMED.search(title):
        return None
    return next((label for label, rule in _TITLE_RULES if rule.search(title)), None)


def dashboard_briefing(db: Session, now: datetime | None = None, *, limit: int = 16) -> dict:
    limit = max(1, min(100, limit))
    # published_at stores naive UTC. Fetch only the fields used on the dashboard.
    end = (now or datetime.now(UTC)).astimezone(UTC).replace(tzinfo=None)
    article = NewsArticle
    query = (
        select(
            article.id,
            article.title,
            article.title_zh,
            article.source,
            article.published_at,
            case((verified_rating(article), article.importance)).label("importance"),
        )
        .where(
            article.duplicate_of.is_(None),
            article.published_at.between(end - timedelta(days=1), end),
        )
        .order_by(article.published_at.desc(), article.id.desc())
    )
    rated = db.execute(query.where(article.importance >= 3, verified_rating(article)).limit(max(48, limit))).all()
    recent = db.execute(query.limit(max(512, limit * 10))).all()
    seen = set()
    groups: dict[str, list[dict]] = {"rated": [], "hint": [], "latest": []}
    for row in [*rated, *recent]:
        title = (row.title_zh or "").strip() or row.title.strip()
        key = re.sub(r"\W+", "", unicodedata.normalize("NFKC", title).casefold())
        if not key or key in seen:
            continue
        seen.add(key)
        hint = _hint(row.title) if row.importance is None else None
        kind = "rated" if (row.importance or 0) >= 3 else "hint" if hint else "latest"
        groups[kind].append(
            {
                "id": row.id,
                "source": row.source,
                "title": title,
                "published_at": row.published_at.replace(tzinfo=UTC).isoformat(),
                "kind": kind,
                "topic": hint,
                "symbols": [],
            }
        )

    selected: list[dict] = []
    sources: Counter = Counter()
    topics: Counter = Counter()
    # Preserve qualified headlines. Limit repeated topics and publishers among
    # rule hints, then use the newest remaining stories to fill a sparse feed.
    for group in ("rated", "hint", "latest"):
        for item in groups[group]:
            if len(selected) >= limit or (group == "hint" and len(selected) >= 8):
                break
            if group != "rated" and sources[item["source"]] >= 2:
                continue
            if group == "hint" and topics[item["topic"]] >= 3:
                continue
            selected.append(item)
            sources[item["source"]] += 1
            topics[item["topic"]] += 1
    if len(selected) < limit:
        chosen_ids = {item["id"] for item in selected}
        rest = (i for i in groups["hint"] + groups["latest"] if i["id"] not in chosen_ids)
        for item in sorted(rest, key=lambda i: i["published_at"], reverse=True):
            selected.append({**item, "kind": "latest", "topic": None})
            if len(selected) == limit:
                break
    if selected:
        by_id = {item["id"]: item for item in selected}
        link = NewsArticleSymbol
        symbols = (
            select(link.article_id, link.symbol)
            .where(trusted_link(), link.article_id.in_(by_id))
            .order_by(link.confidence.desc(), link.symbol)
        )
        for article_id, symbol in db.execute(symbols):
            if len(by_id[article_id]["symbols"]) < 3:
                by_id[article_id]["symbols"].append(symbol)
    return {"items": selected}
