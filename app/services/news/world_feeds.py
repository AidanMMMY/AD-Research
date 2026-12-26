"""Opt-in public headlines in the existing global RSS job, never article copies.

Only enable individually approved slugs in NEWS_WORLD_RSS_SOURCES (comma-separated).
The processing restrictions stay in place for stored links even after opting out.
Publisher guidance: https://agenciabrasil.ebc.com.br/sobre
and https://news.mongabay.com/copyright/creative-commons/
"""

import os

WORLD_FEEDS = (
    (
        "agencia_brasil",
        "Agência Brasil",
        "https://agenciabrasil.ebc.com.br/rss/ultimasnoticias/feed.xml",
        "pt",
        "macro",
    ),
    ("mongabay", "Mongabay", "https://news.mongabay.com/feed/", "en", "macro"),
)
LINK_ONLY_SOURCES = frozenset(f"global_{feed[0]}" for feed in WORLD_FEEDS)


def feed_enabled(slug: str) -> bool:
    source = f"global_{slug}"
    if source not in LINK_ONLY_SOURCES:
        return True
    return source in {key.strip() for key in os.getenv("NEWS_WORLD_RSS_SOURCES", "").split(",")}
