"""Ticker / cashtag / subreddit → internal symbol extraction.

Shared by every crawler (Yahoo / CNBC / SEC / Reddit / ...) so that
downstream sentiment jobs see the same ``CODE.US`` form regardless of
upstream spelling.

Only marked US symbols, curated issuer hints and subreddit mappings
are candidates. Persisted links require independent listing and text evidence.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

# Nickname → ticker map for companies mentioned without a cashtag.
_NICKNAME_MAP = {
    "TESLA": "TSLA",
    "APPLE": "AAPL",
    "MICROSOFT": "MSFT",
    "AMAZON": "AMZN",
    "GOOGLE": "GOOGL",
    "ALPHABET": "GOOGL",
    "META": "META",
    "FACEBOOK": "META",
    "NETFLIX": "NFLX",
    "NVIDIA": "NVDA",
    "AMD": "AMD",
    "INTEL": "INTC",
    "BERKSHIRE": "BRK.B",
    "COINBASE": "COIN",
    "ROBINHOOD": "HOOD",
    "PALANTIR": "PLTR",
    "BAIDU": "BIDU",
    "ALIBABA": "BABA",
    "PDD": "PDD",
    "PDD HOLDINGS": "PDD",
    "XPENG": "XPEV",
    "LI AUTO": "LI",
    "NIO": "NIO",
    "BYD": "BYDDY",
    "JPMORGAN": "JPM",
    "GOLDMAN": "GS",
    "GOLDMAN SACHS": "GS",
    "MORGAN STANLEY": "MS",
    "WALMART": "WMT",
    "DISNEY": "DIS",
    "NIKE": "NKE",
    "COCA COLA": "KO",
    "COCA-COLA": "KO",
    "PEPSI": "PEP",
    "PEPSICO": "PEP",
    "EXXON": "XOM",
    "CHEVRON": "CVX",
}

# r/{ticker_lower} handle mapping.  Reddit per-ticker sub names are
# inconsistent, so we only handle the popular ones.
_TICKER_SUBREDDIT = {
    "tsla": "TSLA", "tesla": "TSLA",
    "aapl": "AAPL", "apple": "AAPL",
    "msft": "MSFT", "microsoft": "MSFT",
    "amzn": "AMZN", "amazon": "AMZN",
    "googl": "GOOGL", "google": "GOOGL", "alphabet": "GOOGL",
    "meta": "META", "facebook": "META",
    "nflx": "NFLX", "netflix": "NFLX",
    "nvda": "NVDA", "nvidia": "NVDA",
    "amd": "AMD",
    "intc": "INTC", "intel": "INTC",
    "coin": "COIN", "coinbase": "COIN",
    "hood": "HOOD", "robinhood": "HOOD",
    "pltr": "PLTR", "palantir": "PLTR",
    "baba": "BABA", "alibaba": "BABA",
    "nio": "NIO", "xpev": "XPEV", "li": "LI",
    "jpm": "JPM", "gs": "GS", "ms": "MS",
    "wmt": "WMT", "dis": "DIS", "nke": "NKE",
    "ko": "KO", "pep": "PEP", "xom": "XOM", "cvx": "CVX",
    "spy": "SPY", "qqq": "QQQ", "iwm": "IWM", "vti": "VTI",
    "voo": "VOO", "arkk": "ARKK", "arkg": "ARKG", "arkw": "ARKW",
    "tqqq": "TQQQ", "sqqq": "SQQQ", "upro": "UPRO", "spxu": "SPXU",
    "gld": "GLD", "slv": "SLV", "uso": "USO", "tlt": "TLT",
}

_SUBREDDIT_RE = re.compile(r"\br/([A-Za-z0-9_]+)", flags=re.IGNORECASE)


def _to_internal(ticker: str) -> str:
    """Normalise a raw ticker to our internal ``XXXX.US`` form."""
    t = ticker.upper().strip().rstrip(".")
    return f"{t}.US"


def extract_symbols(
    text: str | None,
    *,
    subreddit: str | None = None,
    url: str | None = None,
) -> set[str]:
    """Return a set of internal ``XXXX.US`` codes from arbitrary text.

    ``subreddit`` and ``url`` are optional Reddit-specific hints.
    The function never raises.
    """
    found: set[str] = set()
    if not text and not subreddit and not url:
        return found

    haystack = (text or "").upper()

    from app.services.news.evidence import marked_us_codes

    found.update(marked_us_codes(text or ""))

    # 3) Subreddit handles.
    for src in (text, url):
        if not src:
            continue
        for m in _SUBREDDIT_RE.finditer(src):
            sub = m.group(1).lower()
            if sub in _TICKER_SUBREDDIT:
                found.add(_to_internal(_TICKER_SUBREDDIT[sub]))
    if subreddit and subreddit.lower() in _TICKER_SUBREDDIT:
        found.add(_to_internal(_TICKER_SUBREDDIT[subreddit.lower()]))

    # 4) Nickname map (lowest confidence — only used for visibility).
    for nick, ticker in _NICKNAME_MAP.items():
        # Word boundary match to avoid "AAPL" matching "APPLE" partial.
        if nick != ticker and re.search(rf"\b{re.escape(nick)}\b", haystack):
            found.add(_to_internal(ticker))

    return found


def merge_symbols(*sets: Iterable[str] | None) -> set[str]:
    """Combine multiple symbol sets into one deduplicated set."""
    out: set[str] = set()
    for s in sets:
        if not s:
            continue
        for x in s:
            out.add(x)
    return out
