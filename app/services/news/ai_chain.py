"""Headline leads and separate A-share sector samples. No crawling, inference or writes."""

import re
import unicodedata
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from urllib.parse import parse_qsl, urlsplit
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models.fund_flow import SectorFundFlow
from app.services.news._model_loader import NewsArticle
from app.services.news.reading_evidence import eligible
from app.services.news.sources.ai_cn_batch import AI_CN_FEEDS
from app.services.news.sources.ai_us_batch import AI_US_FEEDS
from app.services.news.sources.asia_en_batch import ASIA_EN_FEEDS
from app.services.news.sources.global_rss_batch import GLOBAL_RSS_FEEDS
from app.services.news.sources.official_batch import OFFICIAL_FEEDS
from app.services.news.sources.zh_blog_batch import ZH_BLOG_FEEDS
from app.services.news.sources.zh_media_batch import ZH_MEDIA_FEEDS
from app.services.news.sources.zh_multi_batch import ZH_MULTI_FEEDS
from app.services.news.world_feeds import LINK_ONLY_SOURCES

_MAX_ROWS = 75_000
_STORIES = 12
_SOURCE_NAMES = {
    "cninfo": "巨潮资讯",
    "cls": "财联社",
    "sina_finance": "新浪财经",
    "sec_edgar": "SEC EDGAR",
    "jiemian": "界面新闻",
    "huxiu": "虎嗅",
    "chinanews_finance": "中国新闻网",
    "yahoo_finance": "Yahoo Finance",
    **{row[0]: row[1] for row in AI_CN_FEEDS + AI_US_FEEDS + ASIA_EN_FEEDS},
    **{f"global_{row[0]}": row[1] for row in GLOBAL_RSS_FEEDS},
    **{f"ofc_{row[0]}": row[1] for row in OFFICIAL_FEEDS},
    **{f"zhb_{row[0]}": row[1] for row in ZH_BLOG_FEEDS},
    **{f"zhm_{row[0]}": row[1] for row in ZH_MEDIA_FEEDS},
    **{f"zhx_{row[0]}": row[1] for row in ZH_MULTI_FEEDS},
}
# These are overlapping proxies. Never add their balances across sectors.
_SEGMENTS = {
    "chips": ("芯片设计与加速器", [("行业", "数字芯片设计")]),
    "fabrication": (
        "晶圆设备、封装与 HBM",
        [("行业", "半导体设备"), ("概念", "先进封装"), ("概念", "高带宽内存")],
    ),
    "network": ("光通信与网络", [("概念", "光通信模块"), ("概念", "CPO概念")]),
    "datacenter": ("服务器、数据中心与液冷", [("概念", "数据中心"), ("概念", "液冷服务器")]),
    "power": ("供电与电网", [("概念", "智能电网"), ("行业", "电网设备")]),
    "cloud": ("云与大模型", [("概念", "云计算")]),
    "applications": ("应用与商业化", [("概念", "AI智能体"), ("行业", "软件开发")]),
}

# A specific component can qualify without AI in the title. Avoid matching
# generic "chip", "server", "power", "order", or "AI" in isolation.
_COMPONENTS = {
    "chips": "芯片设计|芯片架构|图形处理器|算力芯片|gpu|gpus|tpu|tpus|npu|chip design|ai accelerator|ai accelerators",
    "fabrication": "晶圆|光刻机|半导体设备|先进封装|芯片封装|高带宽内存|hbm|hbm2|hbm3|hbm3e|hbm4|hbm4e|cowos|wafer|wafers|chip foundry|semiconductor equipment|advanced packaging|high bandwidth memory|high-bandwidth memory|lithography",
    "network": "光模块|光通信|光互连|硅光子|共封装光学|cpo概念|光交换机|高速互连|infiniband|optical transceiver|optical transceivers|optical interconnect|optical interconnects|silicon photonics|co-packaged optics",
    "datacenter": "数据中心|智算中心|算力中心|液冷服务器|机柜液冷|算力集群|data center|data centers|datacenter|datacenters|data centre|data centres|liquid cooling|server rack|server racks",
    "power": "电网投资|输变电|电网设备|电网扩容|电网建设|电网接入|电网负荷|供电容量|电力需求|用电需求|power grid|electric grid|grid connection|power demand|electricity demand|energy demand|electricity consumption",
    "cloud": "云计算|云服务|公有云|大语言模型|大模型|多模态模型|推理模型|基础模型|生成模型|llm|llms|cloud computing|cloud services|cloud infrastructure|language model|language models|foundation model|chatgpt|deepseek|qwen",
    "applications": "智能体|具身智能|智能客服|智能助手|智能驾驶|自动驾驶|生成式搜索|聊天机器人|chatbot|chatbots|copilot",
}
_CONTEXT = {
    "chips": r"芯片|加速卡|加速器|\bchips?\b|\baccelerators?\b|\basics?\b",
    "network": r"光纤|以太网|网络交换机|\bcpo\b|\bethernet\b",
    "datacenter": r"服务器|液冷|机房|\bservers?\b",
    "power": r"电网|供电|用电|电力|变压器|\bon[- ]site power\b|\belectricity\b|\bpower supply\b",
    "cloud": r"模型发布|模型训练|模型推理|模型部署|\bmodels?\b",
    "applications": r"商业化|付费用户|付费订阅|企业应用|应用落地|应用场景|智能终端|应用软件|助手|订阅收入|\bagents?\b|\bapps?\b|\bmonetization\b|\bpaying users\b",
}
_EXPLICIT = re.compile(
    r"人工智能|生成式智能|大模型|大语言模型|具身智能|智能体|算力芯片|"
    r"(?<![a-z0-9])(?:ai|genai|aigc|llms?|chatgpt|gpt|openai|deepseek|anthropic|qwen|artificial intelligence|machine learning)(?![a-z])"
)
# One pass over original titles, avoiding seven expensive alternations per row.
_PARTS = {term: key for key, terms in _COMPONENTS.items() for term in terms.split("|")}
# Group by first character to keep the common no-match path inexpensive.
_PREFIXES: dict[str, list[str]] = defaultdict(list)
for _term in sorted(_PARTS, key=len, reverse=True):
    _PREFIXES[_term[0]].append(_term[1:])
_FIND = re.compile(
    "|".join(first + "(?:" + "|".join(words) + ")" for first, words in _PREFIXES.items())
)
_EVENTS = (
    (
        "说法待核",
        r"网传|传闻|未证实|未确认|并未|暂无|没有|未接到|未收到|未取得|否决|据传|否认|辟谣|是否|[?？]|\brumou?rs?\b|\bdenies\b",
    ),
    (
        "风险或反例",
        r"推迟|延期|(?<!低)延迟交付|削减|下调|取消|暂停|撤单|砍单|受限|瓶颈|不及预期|未签|未获|尚无|\b(?:cuts?|delays?|delayed|cancels?|cancelled|constraints?|shortages?)\b",
    ),
    (
        "规划或预期",
        r"计划|拟建|将签|拟采购|拟签|拟扩|拟投|拟采|意向|预计|有望|预测|\b(?:plans?|expects?|proposes?|forecasts?|could)\b",
    ),
    ("订单或签约线索", r"订单|签约|签订|中标|获单|\b(?:orders?|contracts?|deals?)\b"),
    (
        "交付或投产线索",
        r"交付|投产|量产|出货|并网|\b(?:shipments?|delivers?|deliveries|mass production)\b",
    ),
    ("营收线索", r"营收|营业收入|确认收入|\brevenues?\b"),
    ("建设或扩产线索", r"扩产|扩建|扩容|开工|新建|资本开支|\b(?:expands?|expansion|capex)\b"),
)
_DEFAULT_EVENT = "仅标题线索"
_DEMAND = re.compile(r"需求|产能|市占率|市场份额|\b(?:demand|capacity|market share)\b")


def _classify(title: str) -> tuple[dict[str, str], str, str]:
    # Fold only full-width ASCII here; evidence offsets are into the original.
    text = re.sub("[！-～]", lambda m: chr(ord(m[0]) - 0xFEE0), title).lower()
    hits = {}
    for match in _FIND.finditer(text):
        term = match[0]
        if term.isascii():
            left = text[max(0, match.start() - 1) : match.start()]
            right = text[match.end() : match.end() + 1]
            if re.match("[a-z0-9]", left) or re.match("[a-z0-9]", right):
                continue
        hits.setdefault(_PARTS[term], title[match.start() : match.end()])
    explicit = bool(_EXPLICIT.search(text))
    if explicit:
        for key, pattern in _CONTEXT.items():
            match = re.search(pattern, text)
            if match:
                hits.setdefault(key, title[match.start() : match.end()])
    event = _DEFAULT_EVENT
    if hits:
        event = next((name for name, pattern in _EVENTS if re.search(pattern, text)), event)
        if event == _DEFAULT_EVENT and _DEMAND.search(text):
            event = "需求或产能线索"
    return hits, "direct" if explicit else "adjacent", event


def _url_key(url: str):
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
        ):
            return None
        if re.search(r"[\s\\\x00-\x1f]", url):
            return None
        params = tuple(
            (k, v)
            for k, v in parse_qsl(parsed.query, keep_blank_values=True)
            if not k.lower().startswith("utm_") and k.lower() not in {"fbclid", "gclid"}
        )
        # Retain IDs, path case and fragment routes. A feed landing page alone
        # cannot establish two different headlines refer to the same story.
        return parsed.hostname, parsed.port, parsed.path, params, parsed.fragment
    except ValueError:
        return None


def _headlines(db: Session, start: datetime, end: datetime):
    a = NewsArticle
    # Both columns are stored as naive UTC. No body, translations, or symbols
    # are loaded during the scan. Keep the selected results bounded separately.
    query = (
        select(a.id, a.source, a.title, a.published_at, a.url)
        .where(
            a.published_at >= start.replace(tzinfo=None),
            a.published_at < end.replace(tzinfo=None),
            a.fetched_at < end.replace(tzinfo=None),
            a.duplicate_of.is_(None),
        )
        .order_by(a.published_at.desc(), a.id.desc())
        .limit(_MAX_ROWS + 1)
        .execution_options(yield_per=1024)
    )
    stories = []
    titles, urls = {}, {}
    limited = False
    for index, row in enumerate(db.execute(query)):
        if index == _MAX_ROWS:
            limited = True
            break
        hits, scope, event = _classify(row.title)
        if not hits:
            continue
        # Preserve decimals, +/- signs, dates and competing numerical claims.
        title_key = " ".join(unicodedata.normalize("NFKC", row.title).casefold().split())
        url_key = _url_key(row.url)
        by_url = url_key and (url_key[2] not in ("", "/") or url_key[3] or url_key[4])
        previous = titles.get(title_key) or (urls.get(url_key) if by_url else None)
        if previous:
            previous["merged_count"] += 1
            continue
        story = {
            "id": row.id,
            "title": row.title,
            "source": row.source,
            "source_name": _SOURCE_NAMES.get(row.source, row.source),
            "published_at": row.published_at.replace(tzinfo=UTC).isoformat(),
            "url": row.url if url_key else None,
            "event": event,
            "scope": scope,
            "segments": list(hits),
            "merged_count": 0,
            "hits": hits,
        }
        titles[title_key] = story
        if by_url:
            urls[url_key] = story
        stories.append(story)
    return stories, limited


def _details(db: Session, ids: set[int]) -> dict:
    if not ids:
        return {}
    a = NewsArticle
    state = case(
        (a.source.in_(LINK_ONLY_SOURCES), "title"),
        (
            eligible(a) & (a.engagement["reading_check"]["result"].as_string() != "flash"),
            "full",
        ),
        ((func.trim(a.summary) != "") | (func.trim(a.body) != ""), "excerpt"),
        else_="title",
    )
    return {
        r.id: {"text_state": r.state, "title_zh": r.title_zh or None}
        for r in db.execute(select(a.id, a.title_zh, state.label("state")).where(a.id.in_(ids)))
    }


def _market(db: Session, end: datetime):
    f = SectorFundFlow
    filters = (
        f.sector_type.in_(("行业", "概念")),
        f.trade_date <= end.astimezone(ZoneInfo("Asia/Shanghai")).date(),
        f.fetched_at < end,
    )
    dates = list(
        db.scalars(
            select(f.trade_date).where(*filters).distinct().order_by(f.trade_date.desc()).limit(5)
        )
    )[::-1]
    names = [name for _, samples in _SEGMENTS.values() for _, name in samples]
    rows = db.execute(
        select(f.sector_type, f.sector_name, f.trade_date, f.main_net_inflow).where(
            *filters, f.trade_date.in_(dates), f.sector_name.in_(names)
        )
    )
    flows = {(r.sector_type, r.sector_name, r.trade_date): r.main_net_inflow for r in rows}

    def sample(kind, name):
        values = [flows.get((kind, name, day)) for day in dates]
        valid = [v for v in values if v is not None and v.is_finite()]
        last = values[-1] if values else None
        return {
            "name": name,
            "sector_type": kind,
            "days": len(valid),
            "net_yi": (
                float(last / Decimal(10**8)) if last is not None and last.is_finite() else None
            ),
            "five_day_net_yi": float(sum(valid) / Decimal(10**8)) if len(valid) == 5 else None,
        }

    return [d.isoformat() for d in dates], sample


def industry_chain(db: Session, window: str, now: datetime | None = None) -> dict:
    end = (now or datetime.now(UTC)).astimezone(UTC)
    start = end - {"24h": timedelta(days=1), "7d": timedelta(days=7)}[window]
    stories, limited = _headlines(db, start, end)
    grouped = defaultdict(list)
    for story in stories:
        for key in story["segments"]:
            grouped[key].append(story)
    # Stable sort keeps newest-first order within each relevance tier.
    selected = {}
    for key, group in grouped.items():
        selected[key] = sorted(
            group,
            key=lambda s: (
                s["event"] == "说法待核",
                s["event"] == _DEFAULT_EVENT,
                s["scope"] != "direct",
            ),
        )[:_STORIES]
    details = _details(db, {s["id"] for group in selected.values() for s in group})
    dates, sample = _market(db, end)
    segments = []
    for key, (label, samples) in _SEGMENTS.items():
        items = []
        for story in selected.get(key, []):
            if story["id"] in details:
                item = {**story, **details[story["id"]]}
                item["matched"] = item.pop("hits")[key]
                items.append(item)
        segments.append(
            {
                "key": key,
                "label": label,
                "count": len(grouped[key]),
                "source_count": len({s["source"] for s in grouped[key]}),
                "direct_count": sum(s["scope"] == "direct" for s in grouped[key]),
                "items": items,
                "markets": [sample(*pair) for pair in samples],
            }
        )
    return {
        "window": window,
        "start_at": start.isoformat(),
        "end_at": end.isoformat(),
        "limited": limited,
        "unique_count": len(stories),
        "merged_count": sum(s["merged_count"] for s in stories),
        "market_dates": dates,
        "segments": segments,
    }
