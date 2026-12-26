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
    ("orf_news", "ORF · Nachrichten", "https://rss.orf.at/news.xml", "de", "macro"),
    ("orf_science", "ORF · Science", "https://rss.orf.at/science.xml", "de", "macro"),
    (
        "service_public_fr",
        "www.service-public.gouv.fr",
        "https://www.service-public.gouv.fr/abonnements/rss/actu-actualites-particuliers.rss",
        "fr",
        "macro",
    ),
    (
        "elpais_internacional",
        "El País · Internacional",
        "https://feeds.elpais.com/mrss-s/pages/ep/site/elpais.com/section/internacional/portada",
        "es",
        "macro",
    ),
    ("chequeado", "Chequeado", "https://chequeado.com/feed/", "es", "macro"),
)
# Feed distributors and article hosts can differ. Never follow arbitrary redirects.
ARTICLE_HOSTS = {
    "orf_news": "orf.at",
    "orf_science": "science.orf.at",
    "elpais_internacional": "elpais.com",
}
LINK_ONLY_SOURCES = frozenset(f"global_{feed[0]}" for feed in WORLD_FEEDS)


def feed_enabled(slug: str) -> bool:
    source = f"global_{slug}"
    if source not in LINK_ONLY_SOURCES:
        return True
    return source in {key.strip() for key in os.getenv("NEWS_WORLD_RSS_SOURCES", "").split(",")}
