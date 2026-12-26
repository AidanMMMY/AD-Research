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
# Stable hourly job IDs. Add at most one extra request to each selected batch.
DESK_FEEDS = {
    "b": (
        "vnexpress_world",
        "VnExpress · Thế giới",
        "https://vnexpress.net/rss/the-gioi.rss",
        "vi",
        "macro",
    ),
    "c": (
        "antara_biz",
        "ANTARA · Bisnis",
        "https://www.antaranews.com/rss/ekonomi-bisnis.xml",
        "id",
        "macro",
    ),
    "d": (
        "voices_it",
        "Global Voices · Italiano",
        "https://it.globalvoices.org/feed/",
        "it",
        "macro",
    ),
    "e": (
        "pressenza_de",
        "Pressenza · International DE",
        "https://www.pressenza.com/de/-/international-de/feed/",
        "de",
        "macro",
    ),
    "f": (
        "voices_es",
        "Global Voices · Español",
        "https://es.globalvoices.org/feed/",
        "es",
        "macro",
    ),
    "g": (
        "vnexpress_business",
        "VnExpress · Kinh doanh",
        "https://vnexpress.net/rss/kinh-doanh.rss",
        "vi",
        "macro",
    ),
    "h": (
        "antara_world",
        "ANTARA · Internasional",
        "https://www.antaranews.com/rss/dunia-internasional.xml",
        "id",
        "macro",
    ),
    "i": (
        "pressenza_fr",
        "Pressenza · International FR",
        "https://www.pressenza.com/fr/-/international-fr/feed/",
        "fr",
        "macro",
    ),
    "j": (
        "voices_fr",
        "Global Voices · Français",
        "https://fr.globalvoices.org/feed/",
        "fr",
        "macro",
    ),
    "k": (
        "pressenza_it",
        "Pressenza · Internazionale",
        "https://www.pressenza.com/it/-/internazionale/feed/",
        "it",
        "macro",
    ),
}
LINK_ONLY_SOURCES = frozenset(f"global_{feed[0]}" for feed in (*WORLD_FEEDS, *DESK_FEEDS.values()))
SEA_SOURCES = (
    "global_vnexpress_world",
    "global_vnexpress_business",
    "global_antara_world",
    "global_antara_biz",
    "asen_vnexpress_news",
    "asen_vnexpress_biz",
    "asen_malay_mail_biz",
    "asen_businesstoday_my",
    "asen_thaienquirer",
    "asen_thaiger",
    "asen_straits_asia",
)
INTERNATIONAL_DESKS = (
    "global_vnexpress_world",
    "global_antara_world",
    "global_elpais_internacional",
    "global_pressenza_it",
    "global_pressenza_de",
    "global_pressenza_fr",
    "global_voices_it",
    "global_voices_es",
    "global_voices_fr",
)
# 'macro' is a storage bucket, not proof of international coverage.
MIXED_DESKS = (
    "global_service_public_fr",
    "global_chequeado",
    "global_agencia_brasil",
    "global_vnexpress_business",
    "global_antara_biz",
    "global_orf_news",
)


def feed_enabled(slug: str) -> bool:
    source = f"global_{slug}"
    if source not in LINK_ONLY_SOURCES:
        return True
    return source in {key.strip() for key in os.getenv("NEWS_WORLD_RSS_SOURCES", "").split(",")}
