"""Evidence-first periodic China trade watch. Freeze public evidence before model review."""

import re
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.digest import OpportunityEdition
from app.services.digest.radar_notes import annotation
from app.services.news._model_loader import NewsArticle
from app.services.news.reading_evidence import eligible
from app.services.news.trade import sea_trade
from app.services.news.world_feeds import LINK_ONLY_SOURCES

SHANGHAI = ZoneInfo("Asia/Shanghai")
WEEK = timedelta(days=7)
SCAN_LIMIT = 85000
MAX_TOPICS = 12
# Explicit names, not guessed ticker symbols. All matches are leads only.
NAMES = {
    "比亚迪": "比亚迪|byd",
    "长城汽车": "长城汽车|great wall motor[s]?|gwm",
    "上汽集团": "上汽集团|saic motor",
    "吉利汽车": "吉利汽车|geely",
    "奇瑞": "奇瑞|chery",
    "小鹏汽车": "小鹏汽车|xpeng",
    "宁德时代": "宁德时代|catl",
    "国轩高科": "国轩高科|gotion",
    "亿纬锂能": "亿纬锂能|eve energy",
    "隆基绿能": "隆基绿能|longi solar",
    "阳光电源": "阳光电源|sungrow",
    "小米": "小米|xiaomi",
    "华为": "华为|huawei",
}
PLACES = {
    "马来西亚": "马来西亚|大马|malaysia",
    "越南": "越南|vietnam|việt nam",
    "印尼": "印尼|印度尼西亚|indonesia",
    "泰国": "泰国|thailand|thái lan",
    "菲律宾": "菲律宾|philippines|filipina",
    "新加坡": "新加坡|singapore|singapura",
    "印度": "印度(?!尼西亚)|india",
    "日本": "日本|japan",
    "巴西": "巴西|brazil|brasil",
    "墨西哥": "墨西哥|mexico|méxico",
    "南非": "南非|south africa",
    "澳大利亚": "澳大利亚|澳洲|australia",
    "德国": "德国|germany|deutschland",
    "法国": "法国|france",
    "英国": "英国|united kingdom|britain",
    "西班牙": "西班牙|spain|españa",
    "意大利": "意大利|italy|italia",
    "荷兰": "荷兰|netherlands",
    "美国": "美国|united states|usa",
    "欧洲": "欧洲|europe|europa",
    "中东": "中东|middle east",
}
# Each entry is a verification question and a falsifier, never a performance forecast.
LENSES = {
    "本地制造": (
        "本地组装|组装厂|投资|建厂|工厂|投产|assembly|factory|manufacturing|pabrik|nhà máy|investasi",
        "当地装配能否带动零部件采购？先查项目审批、产线启用和本地供应商招标。",
        "若只签意向书、继续进口整机或产能利用率偏低，不能据此推算新增订单。",
    ),
    "渠道建设": (
        "经销|门店|服务中心|展厅|dealership|3s centre|outlets|showroom|đại lý",
        "网点扩张能否转成有效需求？对照当地注册量、单店销量及售后工单。",
        "若网点增加而库存上升、单店销量下降，需警惕渠道成本挤压利润。",
    ),
    "交付与订单": (
        "交付|出口|订单|中标|签约|exports?|deliveries|contract|tender|ekspor|xuất khẩu",
        "先区分框架、订单、发运与回款，再比较当期新增量及可比单价。",
        "累计数字、订单上限或替代旧供应商，都不足以证明本期市场扩容。",
    ),
    "市场进入": (
        "上市|专利|发布|准入|launch|patent|approval|peluncuran|ra mắt",
        "产品是否真正进入当地市场？依次查准入许可、首批发货及终端销售。",
        "专利申请、传闻与发布计划均可能不转化为上市或销售。",
    ),
    "经营约束": (
        "关税|禁令|诉讼|驳回|反补贴|tariff|lawsuit|ban on|thuế quan",
        "约束涉及哪种产品、何时生效？核对正式决定与受影响的业务范围。",
        "若仅为提案、单一产品争议或仍可上诉，不外推为整个市场的变化。",
    ),
}
TRADE_LENS = (
    "对华供应增加，还是产地份额变化？按月对照中国进口总量、来源地、单价和冷链周转。",
    "若总量持平、仅来源地替换，或降价抵消增量，应下调对新增物流需求的预期。",
)


def _patterns(values):
    return {
        label: re.compile(r"(?<![a-z])(?:" + pattern + r")(?![a-z])", re.I)
        for label, pattern in values.items()
    }


COMPANIES = _patterns(NAMES)
MARKETS = _patterns(PLACES)
SIGNALS = {key: re.compile(value[0], re.I) for key, value in LENSES.items()}
EXCLUDE = re.compile(r"ETF|早报|晚报|盘点|今日要闻|本周回顾|这些新闻|其他大新闻|roundup", re.I)


def latest_cutoff(now: datetime, period: str = "week") -> date:
    today = now.astimezone(SHANGHAI).date()
    if period == "quarter":
        return today.replace(day=1, month=1 + (today.month - 1) // 3 * 3)
    if period == "month":
        return today.replace(day=1)
    if period != "week":
        raise ValueError("Unknown period")
    return today - timedelta(days=(today.weekday() + 1) % 7)


def _lead(source, title):
    if (
        not title
        or EXCLUDE.search(title)
        or re.search(r"[；;丨｜|]|简讯合集|内参|速览|日报|周报|一周要闻", title)
    ):
        return None
    companies = [name for name, rx in COMPANIES.items() if rx.search(title)]
    if len(companies) == 1:
        places = [name for name, rx in MARKETS.items() if rx.search(title)]
        lens = next((name for name, rx in SIGNALS.items() if rx.search(title)), None)
        if len(places) == 1 and lens:
            return companies[0], places[0], lens
    if sea_trade(source, title):
        if re.search(r"durian|sầu riêng|榴莲", title, re.I):
            return "榴莲与冷链", "东南亚", "对华贸易"
        if re.search(r"chip|semiconductor|半导体|bán dẫn", title, re.I):
            return "半导体", "东南亚", "对华贸易"
        # Separate unclassified headlines. Do not merge unlike goods.
        return None
    return None


def _label(title):
    return re.sub(r"[\W_]+", "", title.casefold())


def window_start(cutoff: date, period: str) -> date:
    if period == "week":
        return cutoff - WEEK
    prior = cutoff - timedelta(days=1)
    return prior.replace(day=1, month=prior.month - (2 if period == "quarter" else 0))


def _snapshot(db: Session, cutoff: date, period: str = "week") -> dict:
    end = datetime.combine(cutoff, time.min, SHANGHAI).astimezone(UTC).replace(tzinfo=None)
    first_date = window_start(cutoff, period)
    start = end - (cutoff - first_date)
    n = NewsArticle
    groups = defaultdict(list)
    seen = set()
    languages = Counter()
    source_counts = Counter()
    latest = {}
    scanned = 0
    truncated = False
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SET LOCAL statement_timeout='15s'"))
    days = set()
    high = end
    while high > start:
        low = max(start, high - WEEK)
        query = (
            select(n.id, n.published_at, n.fetched_at, n.source, n.language, n.title)
            .where(
                n.duplicate_of.is_(None), eligible(n),
                n.published_at >= low,
                n.published_at < high,
                n.fetched_at < end,
                n.title.is_not(None),
            )
            .order_by(n.published_at.desc(), n.id.desc())
            .limit(SCAN_LIMIT + 1)
            .execution_options(yield_per=1000)
        )
        high = low
        with db.execute(query) as rows:
            for index, row in enumerate(rows):
                if index == SCAN_LIMIT:
                    truncated = True
                    break
                scanned += 1
                days.add((row.published_at + timedelta(hours=8)).date())
                languages[row.language or "unknown"] += 1
                if row.source in LINK_ONLY_SOURCES:
                    continue
                source_counts[row.source] += 1
                latest[row.source] = max(latest.get(row.source, row.fetched_at), row.fetched_at)
                key = _lead(row.source, row.title)
                if not key:
                    continue
                unique = _label(row.title)
                if unique in seen:
                    continue
                seen.add(unique)
                groups[key].append(
                    {
                        "id": row.id,
                        "title": row.title,
                        "source": row.source,
                        "language": row.language,
                        "note": annotation(cutoff.isoformat(), row.source, row.title),
                        "fetched": row.fetched_at.replace(tzinfo=UTC).isoformat(),
                        "published": row.published_at.replace(tzinfo=UTC).isoformat(),
                    }
                )

    from app.services.digest.revisions import current_edition

    previous = current_edition(db,period,first_date)
    prior = previous.payload["counts"] if previous else {}
    buckets = []
    day = first_date
    while day < cutoff:
        buckets.append(day)
        if period == "quarter":
            day = (day.replace(day=28) + timedelta(days=4)).replace(day=1)
        else:
            day += WEEK if period == "month" else timedelta(days=1)
    counts = {}
    topics = []
    for (subject, region, lens), items in groups.items():
        key = f"{subject}/{region}/{lens}"
        question, risk = TRADE_LENS if lens == "对华贸易" else LENSES[lens][1:]
        counts[key] = len(items)
        trend = [0] * len(buckets)
        for item in items:
            day = datetime.fromisoformat(item["published"]).astimezone(SHANGHAI).date()
            trend[max(i for i, b in enumerate(buckets) if b <= day)] += 1
        # Preserve both ends of a multi-week or multi-month sequence.
        evidence = items[:4] if len(items) <= 4 else [*items[:3], items[-1]]
        topics.append(
            {
                "key": key,
                "subject": subject,
                "region": region,
                "lens": lens,
                "question": question,
                "risk": risk,
                "repeated": key in prior,
                "count": len(items),
                "evidence": evidence,
                "trend": trend,
                "prior_count": prior.get(key, 0) if previous else None,
                "desks": len({i["source"] for i in items}),
            }
        )
    # Rank by recurrence then latest publication, without treating syndication as corroboration.
    topics.sort(
        key=lambda t: (
            any(e["note"] for e in t["evidence"]),
            t["repeated"],
            sum(v > 0 for v in t["trend"]),
            t["evidence"][0]["published"],
        ),
        reverse=True,
    )
    featured = topics[:MAX_TOPICS]
    regions = defaultdict(set)
    notes = Counter()
    for topic in featured:
        if topic["lens"] != "对华贸易":
            regions[topic["region"]].add(topic["subject"])
            if any(e["note"] for e in topic["evidence"]):
                notes[topic["region"]] += 1
    focus = max(regions, key=lambda r: (notes[r], len(regions[r])), default=None)
    # Freeze the exact inputs used to compose the headline. A regional
    # label alone cannot separate automotive activity from commodity trade.
    overview_keys = []
    if focus and len(regions[focus]) > 1:
        overview_keys = [
            t["key"] for t in featured if t["region"] == focus and t["lens"] != "对华贸易"
        ]
        featured.sort(key=lambda t: t["region"] != focus)
        names = "、".join(sorted(regions[focus]))
        headline = f"{focus} · {names}的进展能否带来新增需求？"
        summary = f"本期有 {len(regions[focus])} 家企业涉及同一市场。先核对各自所处的阶段，再看当地行业总量和竞争对手份额，区分需求扩张与品牌替代。"
    elif featured:
        first = featured[0]
        focus = first["region"]
        overview_keys = [first["key"]]
        headline = f"{first['subject']} · {first['region']}的{first['lens']}线索"
        summary = first["question"]
    else:
        headline = "本期没有符合条件的线索"
        summary = "当前原题与词表没有形成匹配。请结合来源覆盖核查，不能由此推断市场没有变化。"
    local_auto = {"比亚迪/马来西亚/本地制造", "长城汽车/马来西亚/渠道建设"}
    if local_auto <= {
        t["key"] for t in featured if any(i["note"] for i in t["evidence"])
    }:
        focus = "马来西亚"
        overview_keys = [t["key"] for t in featured if t["key"] in local_auto]
        headline = "马来西亚车市：组装计划与渠道扩张，哪一步能转化为订单？"
        summary = "比亚迪指向本地组装，长城汽车扩展销售与售后网络。前者要等产线和采购落地，后者要看单店销量。两条报道都不能直接证明当地汽车需求上升。"
    lookback = []
    if previous:
        candidates = {t["key"]: t for t in topics}
        for t in previous.payload["topics"]:
            current = candidates.get(t["key"])
            previous_titles = {_label(e["title"]) for e in t["evidence"]}
            changed = (
                [e for e in current["evidence"] if _label(e["title"]) not in previous_titles]
                if current
                else []
            )
            lookback.append(
                {
                    "key": t["key"],
                    "question": t["question"],
                    "risk": t["risk"],
                    "prior": t["evidence"][0]["title"],
                    "new": [e["title"] for e in changed],
                    "ids": [e["id"] for e in changed],
                }
            )
    if period == "quarter":
        from app.services.digest.radar_filings import attach_filings

        attach_filings(db, featured, end.replace(tzinfo=UTC))
    from app.services.news.observations import observations

    monitored = {e["source"] for t in featured for e in t["evidence"]}
    if previous:
        monitored.update(e["source"] for t in previous.payload["topics"] for e in t["evidence"])
    monitored.update({"cninfo", "sec_edgar", "cls", "sina_finance"})
    coverage = observations(
        db, end.replace(tzinfo=UTC), {k: source_counts[k] for k in monitored}, latest
    )
    return {
        "sources": coverage,
        "period": period,
        "lookback": lookback,
        "buckets": [b.isoformat() for b in buckets],
        "counts": counts,
        "days": len(days),
        "calendar_days": (cutoff - first_date).days,
        "headline": headline,
        "focus": focus,
        "overview_keys": overview_keys,
        "summary": summary,
        "version": 1,
        "start": first_date.isoformat(),
        "cutoff": cutoff.isoformat(),
        "scanned": scanned,
        "truncated": truncated,
        "languages": dict(languages),
        "companies": len(NAMES),
        "regions": len(PLACES),
        "matches": len(seen),
        "total": len(topics),
        "previous": previous is not None,
        "topics": featured,
    }


def _frozen_result(edition: OpportunityEdition) -> dict:
    # Preserve idempotency without mistaking an incomplete review for publication.
    review = edition.payload.get("review") or {}
    status = review.get("status")
    if status in ("pending", "held", "restricted", "insufficient"):
        return {"skipped": True, "skip_reason": f"review_{status}", "written": 0}
    return {"skipped": True, "skip_reason": "already_published", "written": 0}


def publish_edition(
    db: Session, now: datetime | None = None, period: str = "week", *, archive: bool = False
) -> dict:
    """Publish once. A rerun returns the frozen edition without re-reading news."""
    instant = now or datetime.now(UTC)
    cutoff = latest_cutoff(instant, period)
    previous = db.get(OpportunityEdition, (period, cutoff))
    if previous:
        return _frozen_result(previous)
    payload = _snapshot(db, cutoff, period)
    if not payload["scanned"]:
        return {"skipped": True, "skip_reason": "no_source_data", "written": 0}
    from app.services.digest.delivery import enqueue
    from app.services.digest.kimi_review import approved
    from app.services.digest.review import review_radar

    db.rollback()  # Snapshot is self-contained. Do not hold a DB connection across inference.
    payload["archive"] = archive
    payload["review"] = review_radar(payload)
    db.add(OpportunityEdition(period=period, cutoff=cutoff, payload=payload))
    try:
        if (
            not archive
            and cutoff == instant.astimezone(SHANGHAI).date()
            and approved(payload["review"])
            and payload["topics"]
            and not payload["review"].get("coverage_gap")
            and not payload["truncated"]
        ):
            enqueue(db, period, cutoff)
        db.commit()
    except IntegrityError:
        db.rollback()
        previous = db.get(OpportunityEdition, (period, cutoff))
        if not previous:
            raise
        return _frozen_result(previous)
    status = payload["review"]["status"]
    reason = None
    if status not in ("off", "passed"):
        reason = "review_" + status
    elif payload["review"].get("coverage_gap"):
        reason = "coverage_gaps"
    return {
        **({"partial_reason": reason} if reason else {}),
        "written": 1,
        "scanned": payload["scanned"],
        "topics": payload["total"],
        "failed": ["scan_cap"] if payload["truncated"] else [],
    }
