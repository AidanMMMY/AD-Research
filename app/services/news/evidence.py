"""Conservative US entity evidence. Keep historical candidate rows for audit."""

import re

from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import aliased
from sqlalchemy.sql.functions import FunctionElement

from app.models.etf import ETFInfo
from app.models.research import SentimentData
from app.services.news._model_loader import NewsArticle, NewsArticleSymbol
from app.services.news.reading_evidence import eligible as eligible
from app.services.news.reading_evidence import qualifies as qualifies
from app.services.news.reading_evidence import rated as rated

US_PIPELINE = "llm_pipeline_us_v2"
PIPELINES = ("llm_pipeline", US_PIPELINE)
_US = r"[A-Z]{1,5}(?:[.][A-Z])?"
_PREFIX = r"(?:^|[^A-Za-z0-9_$.])"
_END = r"(?![A-Za-z0-9_]|[.][A-Za-z])"
_MARKER = r"(?:[$]|(?:NASDAQ|NYSE|AMEX)[ ]*[:：][ ]*)"
_EXPLICIT = re.compile(_PREFIX + rf"(?:{_MARKER}({_US})(?:[.]US)?|({_US})[.]US)" + _END)
_ISSUER = re.compile(
    r"\b(?:incorporated|inc|corp|corporation|limited|ltd|plc|holdings|company|etf)\b", re.I
)


def marked_us_codes(text):
    text = re.sub(r"[$][a-zA-Z.]{1,10}", lambda m: m.group().upper(), text)
    return {(m[1] or m[2]) + ".US" for m in _EXPLICIT.finditer(text)}


# The code, the library issuer prefix and the source text must all agree.
# Some crypto instruments in this library also carry a .US suffix.
_NAMES = {
    "AAPL.US": ("apple", r"苹果公司|苹果股价|苹果发布|Apple Inc|Apple shares|Apple CEO"),
    "GOOGL.US": ("alphabet", r"谷歌|Google|Alphabet Inc"),
    "NVDA.US": ("nvidia", r"英伟达|英偉達|輝達|NVIDIA|Nvidia"),
    "INTC.US": ("intel", r"英特尔|英特爾|Intel Corporation|Intel Corp[.]|Intel shares"),
    "MSFT.US": ("microsoft", r"微软|微軟|Microsoft"),
    "AMZN.US": ("amazon", r"亚马逊公司|亚马逊云|Amazon[.]com|Amazon shares|Amazon Web Services"),
    "AMD.US": ("advanced micro devices", r"超威半导体|Advanced Micro Devices"),
    "TSLA.US": ("tesla", r"特斯拉|Tesla"),
    "AVGO.US": ("broadcom", r"博通公司|Broadcom"),
    "COIN.US": ("coinbase", "Coinbase"),
    "DIS.US": ("walt disney", r"迪士尼|Walt Disney"),
    "PFE.US": ("pfizer", r"辉瑞|Pfizer"),
    "MU.US": ("micron", r"美光科技|Micron Technology"),
    "GM.US": ("general motors", r"通用汽车|General Motors"),
    "BTC.US": ("bitcoin", r"比特币|比特幣|Bitcoin"),
    "ETH.US": ("ethereum", r"以太坊|Ethereum"),
    "SOL.US": ("solana", "Solana"),
    "UNI.US": ("uniswap", "Uniswap"),
    "NEAR.US": ("near protocol", "NEAR Protocol"),
}
_CRYPTO = {"BTC.US", "ETH.US", "SOL.US", "UNI.US", "NEAR.US"}
_MARKETS = ("", "US", "us", "美股")


def issuer_candidates(text):
    return {c for c, (_, pattern) in _NAMES.items() if re.search(pattern, text)}


def us_evidence(row, text, marked):
    if not row or row.status == "delisted":
        return None
    if not re.fullmatch(_US + r"[.]US", row.code):
        return None
    crypto = row.market in ("CRYPTO", "crypto")
    if (row.market or "") not in _MARKETS and not crypto:
        return None
    if row.code in _NAMES:
        prefix, pattern = _NAMES[row.code]
        if not (row.name or "").lower().startswith(prefix) or crypto != (row.code in _CRYPTO):
            return None
        if re.search(pattern, text):
            return "us_issuer"
    if crypto:
        return None
    if row.code in marked:
        return "us_explicit"
    # A ticker-shaped word alone (including a real listed ticker) is insufficient.
    name = (row.name or "").strip().rstrip(".")
    if (
        len(name) >= 7
        and _ISSUER.search(name)
        and re.search(r"(?<![a-zA-Z])" + re.escape(name) + r"(?![a-zA-Z])", text, re.I)
    ):
        return "us_issuer"
    if (
        row.name_zh
        and len(row.name_zh) >= 4
        and re.search("[一-龥]", row.name_zh)
        and row.name_zh in text
    ):
        return "us_issuer"
    return None


class _UrlIndex(FunctionElement):
    """Use the existing URL index in PostgreSQL, with exact equality on every DB."""

    inherit_cache = True


@compiles(_UrlIndex, "postgresql")
def _url_pg(element, compiler, **kw):
    hashed, url = element.clauses
    return f"{compiler.process(hashed, **kw)} = md5({compiler.process(url, **kw)})"


@compiles(_UrlIndex)
def _url_other(element, compiler, **kw):
    return "true"


def _evidence(code, listing, article):
    # Only interpolate a code after validating its alphabet, never arbitrary source text.
    ticker = func.replace(func.substr(code, 1, func.length(code) - 3), ".", "[.]")
    pattern = _PREFIX + "(?:" + _MARKER + "(?:" + ticker + ")(?:[.]US)?|" + ticker + "[.]US)" + _END
    valid = code.regexp_match("^" + _US + "[.]US$")
    original = func.coalesce(article.title, "") + "\n" + func.coalesce(article.body, "")
    named = case({c: pat for c, (_, pat) in _NAMES.items()}, value=code, else_="a^")
    issuer = case({c: prefix + "%" for c, (prefix, _) in _NAMES.items()}, value=code, else_="%")
    us = func.coalesce(listing.market, "").in_(_MARKETS)
    crypto = listing.market.in_(("CRYPTO", "crypto"))
    return and_(
        valid,
        func.coalesce(listing.status, "") != "delisted",
        func.lower(listing.name).like(issuer),
        or_(
            and_(code.in_(sorted(_CRYPTO)), crypto, original.regexp_match(named)),
            and_(
                code.notin_(sorted(_CRYPTO)),
                us,
                or_(
                    original.regexp_match(case((valid, pattern), else_="a^")),
                    and_(code.in_(list(_NAMES)), original.regexp_match(named)),
                ),
            ),
        ),
    )


def trusted_link():
    """Gate all joins before counting/paging, without changing the raw candidates."""
    link = NewsArticleSymbol
    listing = aliased(ETFInfo)
    article = aliased(NewsArticle)
    verified = exists(
        select(1)
        .select_from(article)
        .join(listing, listing.code == link.symbol)
        .where(
            article.id == link.article_id,
            or_(
                and_(
                    link.match_type.in_(("us_explicit", "us_issuer")),
                    func.coalesce(listing.status, "") != "delisted",
                ),
                _evidence(link.symbol, listing, article),
            ),
        )
    ).correlate(link)
    return or_(~link.symbol.endswith(".US"), verified)


def trusted_sentiment():
    """Recheck historical model results by the actual source URL and original text."""
    data = SentimentData
    listing = aliased(ETFInfo)
    article = aliased(NewsArticle)
    verified = exists(
        select(1)
        .select_from(article)
        .join(listing, listing.code == data.instrument_code)
        .where(
            _UrlIndex(article.url_hash, data.url),
            article.url == data.url,
            _evidence(data.instrument_code, listing, article),
        )
    ).correlate(data)
    current = exists(
        select(1).select_from(article).where(
            _UrlIndex(article.url_hash, data.url),
            article.url == data.url,
            # A correction at the same URL must not revive old per-symbol scores.
            article.sentiment_processed_at == data.ingested_at,
            article.published_at == data.published_at,
            rated(article),
        )
    ).correlate(data)
    return or_(
        data.source.notin_(PIPELINES),
        and_(current, or_(data.source != "llm_pipeline", data.instrument_code.is_(None),
                          ~data.instrument_code.endswith(".US"), verified)),
    )
