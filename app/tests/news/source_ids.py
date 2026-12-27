"""Build the non-AI identifier set from checked-in collectors, without HTTP or a DB."""

import ast
from pathlib import Path

from app.services.news import sources
from app.services.news.observations import SOURCE_TO_JOB
from app.services.news.sources.asia_en_batch import ASIA_EN_FEEDS
from app.services.news.sources.edu_batch import EDU_FEEDS
from app.services.news.sources.en_fin_batch import EN_FIN_FEEDS
from app.services.news.sources.global_indie_batch import GLOBAL_INDIE_FEEDS
from app.services.news.sources.global_rss_batch import GLOBAL_RSS_FEEDS
from app.services.news.sources.independent_batch import INDEPENDENT_FEEDS
from app.services.news.sources.official_batch import OFFICIAL_FEEDS
from app.services.news.sources.wechat2rss_batch import WECHAT2RSS_FEEDS
from app.services.news.sources.wechat2rss_batch2 import WECHAT2B_FEEDS
from app.services.news.sources.wechat2rss_batch3 import WECHAT3_FEEDS
from app.services.news.sources.zh_blog_batch import ZH_BLOG_FEEDS
from app.services.news.sources.zh_media_batch import ZH_MEDIA_FEEDS
from app.services.news.sources.zh_multi_batch import ZH_MULTI_FEEDS
from app.services.news.world_feeds import FIELD_SOURCES


def registered_non_ai_sources() -> set[str]:
    ids = set(SOURCE_TO_JOB) | FIELD_SOURCES
    for file in Path(sources.__file__).parent.glob("*.py"):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "source_name" for t in node.targets)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
            ):
                ids.add(node.value.value)
    # Match the persisted RawArticle.source, including each adapter's prefix.
    for prefix, feeds in (
        ("", ASIA_EN_FEEDS),
        ("edu_", EDU_FEEDS),
        ("enf_", EN_FIN_FEEDS),
        ("gind_", GLOBAL_INDIE_FEEDS),
        ("global_", GLOBAL_RSS_FEEDS),
        ("indie_", INDEPENDENT_FEEDS),
        ("ofc_", OFFICIAL_FEEDS),
        ("wechat_", WECHAT2RSS_FEEDS + WECHAT2B_FEEDS + WECHAT3_FEEDS),
        ("zhb_", ZH_BLOG_FEEDS),
        ("zhm_", ZH_MEDIA_FEEDS),
        ("zhx_", ZH_MULTI_FEEDS),
    ):
        ids.update(prefix + row[0] for row in feeds)
    return ids
