"""Read-only company leads from existing symbol links, never inferred business facts."""

import re
import unicodedata
from datetime import UTC, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.etf import ETFInfo
from app.services.news._model_loader import NewsArticle, NewsArticleSymbol
from app.services.news.acceptance import admitted
from app.services.news.ai_chain import _url_key
from app.services.news.evidence import _evidence, marked_us_codes, us_evidence
from app.services.news.world_feeds import LINK_ONLY_SOURCES

_CANDIDATES = 96
_RECENT_IDS = 100_000
_PROMO = re.compile(
    r"荐股群|扫码(?:加|进|领|关注)|加微信|免费领取|限时优惠|付费推广|课程报名|"
    r"\b(?:sponsored (?:post|content)|paid promotion|promo code|join our telegram)\b",
    re.I,
)
# Even a listed name may be an ordinary word (机器人) or a sector (中国石油).
_COMPANY_CONTEXT = (
    r"(?:[：:(（]|股份|公告|披露|发布|拟|董事|股东|回购|营收|净利|业绩|"
    r"年报|季报|半年报|涨停|跌停|股价|中标|签署|回应|投资者|分红|[0-9]{4}年)"
)
_AMBIGUOUS = {"机器人", "中国石油", "中国软件", "中国银行", "中国建筑", "中国电建"}
_STOCK_CONTEXT = r"(?:董事会|股东|回购|净利|年报|半年报|涨停|跌停|股价|分红)"
_FILINGS = {"cninfo", "eastmoney_filings", "sina_filings"}


def _basis(row) -> str | None:
    us = row.code.endswith(".US")
    if not us and row.source in _FILINGS and row.stock_code:
        if str(row.stock_code).strip().upper() not in (row.code, row.code[:6]):
            return None
        return "公告标注证券代码"

    for label, text in (("原题", row.title), ("原文开头", row.intro)):
        if not text:
            continue
        if us:
            marked = marked_us_codes(text)
            if len(marked) > 4:
                continue
            reason = us_evidence(row, text, marked)
            if reason == "us_issuer":
                return label + "提及公司名称"
            if reason == "us_explicit":
                return label + "标注证券代码"
        else:
            if re.search(
                r"(?<![A-Za-z0-9.])" + re.escape(row.code) + r"(?![A-Za-z0-9])", text, re.I
            ):
                return label + "标注证券代码"
            name = row.name.strip()
            context = _STOCK_CONTEXT if name in _AMBIGUOUS else _COMPANY_CONTEXT
            if (
                len(name) >= 3
                and re.search("[一-龥]", name)
                and re.search(re.escape(name) + r"\s*" + context, text)
            ):
                return label + "提及公司名称"
    return None


def signals(db: Session, code: str, name: str) -> list[dict]:
    """Latest six by publication within the last 96 linked article IDs for this stock."""
    if not name or not re.fullmatch(r"(?:[0-9]{6}\.(?:SH|SZ)|[A-Z]{1,5}(?:\.[A-Z])?\.US)", code):
        return []
    a, link, stock = NewsArticle, NewsArticleSymbol, ETFInfo
    # Bound the source material before rechecking the text. No news-wide text search,
    # private collections, translations or model-generated summaries.
    # Resolve the ceiling once. With a scalar subquery PostgreSQL cannot
    # estimate the size of this range and can read all historical links
    # for a popular ticker before applying the cutoff. Bound both ends
    # to the same watermark even if new articles arrive between reads.
    ceiling = db.scalar(select(func.max(a.id)))
    if ceiling is None:
        return []
    candidates = (
        select(link.article_id, link.match_type, link.symbol)
        .where(
            link.symbol == code,
            link.article_id.between(ceiling - _RECENT_IDS + 1, ceiling),
        )
        .order_by(link.article_id.desc())
        .limit(_CANDIDATES)
        .correlate(None)
        .subquery()
    )
    query = (
        select(
            a.id,
            a.title,
            a.source,
            a.published_at,
            a.url,
            a.content_hash,
            func.substr(a.body, 1, 800).label("intro"),
            a.engagement["extra"]["stock_code"].as_string().label("stock_code"),
            stock.code,
            stock.name,
            stock.name_zh,
            stock.status,
            stock.market,
        )
        .select_from(candidates)
        .join(a, a.id == candidates.c.article_id)
        .join(stock, stock.code == candidates.c.symbol)
        .where(
            # Same evidence rule as trusted_link for an active, already joined
            # security. A second correlated scan here is costly for popular US stocks.
            (
                or_(
                    candidates.c.match_type.in_(("us_explicit", "us_issuer")),
                    _evidence(candidates.c.symbol, stock, a),
                )
                if code.endswith(".US")
                else True
            ),
            stock.instrument_type == "STOCK",
            stock.status == "active",
            stock.market == ("US" if code.endswith(".US") else "A股"),
            (stock.name == name) | (stock.name_zh == name),
            a.duplicate_of.is_(None), admitted(a),
            a.published_at <= datetime.now(UTC).replace(tzinfo=None),
            a.source.notin_(LINK_ONLY_SOURCES),
        )
        .order_by(a.published_at.desc(), a.id.desc())
    )
    seen = set()
    results = []
    for row in db.execute(query):
        title = row.title.strip()
        if not title or not row.source.strip() or _PROMO.search(title + "\n" + (row.intro or "")):
            continue
        reason = _basis(row)
        if not reason:
            continue
        # Keep signs, decimal points and numbers distinct. Ignore URL tracking tags,
        # but never collapse different stories that link to the same home page.
        keys = {("title", " ".join(unicodedata.normalize("NFKC", title).casefold().split()))}
        url = _url_key(row.url)
        if url and (url[2] not in ("", "/") or url[3] or url[4]):
            keys.add(("url", url))
        if row.content_hash and len((row.intro or "").strip()) >= 100:
            keys.add(("body", row.content_hash))
        repeated = bool(seen & keys)
        seen.update(keys)
        if repeated:
            continue
        results.append(
            {
                "id": row.id,
                "title": title,
                "source": row.source,
                "date": row.published_at.replace(tzinfo=UTC).isoformat(),
                "basis": reason,
            }
        )
        if len(results) == 6:
            break
    return results
