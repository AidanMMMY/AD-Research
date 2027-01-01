"""Weekly evidence notebooks. Explicitly separate discovery links from model inputs."""

import os
import re
from collections import Counter
from datetime import UTC, datetime, time

from sqlalchemy import select, text

from app.models.digest import OpportunityEdition
from app.services.digest import review
from app.services.digest.radar import SCAN_LIMIT, SHANGHAI, WEEK, latest_cutoff
from app.services.news._model_loader import NewsArticle
from app.services.news.reading_evidence import eligible
from app.services.news.world_feeds import FIELD_SOURCES, LINK_ONLY_SOURCES

# A domain is a question, never a person or an authority.
DOMAINS = {
    "auto": (
        "汽车出海",
        "比亚迪|长城汽车|小鹏|奇瑞|吉利|\\bBYD\\b|GWM Malaysia|Chery|XPeng",
        "海外组装或渠道扩展能否带动终端需求？看注册量、库存和单店销量。",
        "若渠道库存增加而注册量持平，则需求扩张判断缺少支持。",
    ),
    "chips": (
        "半导体产业链",
        "晶圆|封装|光刻机|半导体|芯片出口|TSMC|semiconductor|chip export",
        "政策和资本开支是否转化为实际订单？看设备交付和产能利用率。",
        "若只有计划、许可证未批或交货延迟，不能计入兑现。",
    ),
    "aesthetics": (
        "医美与合规",
        "医美|医疗美容|肉毒素|注射用透明质酸|美容整形|medical aesthetics|cosmetic surgery|dermal fillers|botulinum toxin",
        "获批、机构采购与消费者复购能否相互印证？分开看正规资质、成交单价、投诉和监管通报。",
        "宣传热度、获批或经销商压货不能替代终端复购。",
    ),
    "pets": (
        "宠物食品与医疗",
        r"宠物食品|宠物医院|宠物医疗|宠物经济|宠物保险|猫粮|狗粮|犬猫|\b(?:pet food|pet care|pet insurance|veterinary clinics?|pet ownership|pet spending)\b",
        "养宠家庭数、单宠支出与就诊频率怎么变？分别核实主粮复购、诊疗量与保险理赔。",
        "若只有提价或渠道备货而真实销量与复购走低，不能外推需求增长。",
    ),
    "aging": (
        "养老与长期照护",
        "养老院|养老服务|养老机构|居家养老|失能老人|长期护理|长护险|银发经济|老龄化|senior housing|home health care|aged care|long.term care|nursing homes?|elder care",
        "居家照护和机构床位需求能否转成实际入住与付费？看护理人力、支付来源和入住率。",
        "若护理员不足、支付资格受限或项目闲置，新增床位不能视作收入。",
    ),
    "consumer": (
        "消费与零售",
        "客流|同店|复购|客单价|零售额|消费券|零售商|retail sales|same.store sales|consumer spending",
        "销量提升来自真实复购还是促销？对照同店销量、客单价和折扣。",
        "若销量靠低价换取且毛利下降，应下调对盈利改善的预期。",
    ),
    "culture": (
        "文化、艺术与娱乐",
        "票房|首映|订阅用户|流媒体|游戏版号|演唱会|音乐节|博物馆|艺术展|box office|streaming service|art fair",
        "内容热度能否转成付费？对照票房、会员净增和后续续费。",
        "若曝光增加但付费率或复购下降，不能外推持久需求。",
    ),
    "social": (
        "网络文化、生活与社会",
        "网红|短视频|社交平台|直播带货|生活方式|城市更新|居住成本|creator economy|influencer|housing cost|social media",
        "生活方式变化是否带来持续支出？观察真实交易、留存和家庭开支。",
        "短期传播或单一平台榜单不能证明普遍改变。",
    ),
    "work": (
        "劳动力与迁移",
        "农民工|劳工|移民|招聘需求|就业人口|劳动力|migration|migrant worker|labor market|labour market",
        "人口和岗位变化是否重塑服务需求？比较净迁移、真实工资与职位空缺。",
        "若失业下降源于退出劳动力市场，不能据此推断招聘扩张。",
    ),
    "health": (
        "公共卫生",
        "疾控|疫情|疫苗接种|传染病|outbreak|epidemic|public health",
        "健康风险是否转化为医疗需求？核对监测口径、就诊和采购。",
        "检测扩围也会抬高病例数，不能只凭通报量推断需求。",
    ),
    "power": (
        "能源与电网",
        "电网|储能招标|变压器|并网|grid connection|power grid|electric utility",
        "负荷增长能否带动采购？跟踪并网审批、招标与实际交付。",
        "若项目排队延长、招标取消或容量闲置，需重新判断。",
    ),
    "water": (
        "水资源与农业",
        "水资源|农产品|灌溉|粮食产量|干旱|irrigation|crop yield|water scarcity|drought",
        "供给冲击是否传到价格？看受灾面积、单产、库存和进口。",
        "若库存和替代产地覆盖损失，价格冲击可能短暂。",
    ),
    "freight": (
        "航运与跨境物流",
        "集装箱|海运费|港口吞吐量|铁路货运|freight rates|container shipping|port congestion",
        "运价变化来自货量还是绕航和运力收缩？对照装载率与吞吐量。",
        "若运价上涨而实际货量下滑，不能据此推断需求走强。",
    ),
    "cities": (
        "城市与公共服务",
        "公交线路|地铁开通|保障房|公共交通|public transport|social housing|urban transit",
        "城市建设改变了客流和居住成本吗？",
        "若项目还在规划或实际客流下降，需重新评估。",
    ),
    "education": (
        "教育与技能",
        "职业教育|高校招生|教育支出|入学率|school enrollment|tuition fees|vocational training",
        "招生变化是否与就业或支付意愿一致？",
        "招生计划不能当成实际入学，毕业去向还需跟进。",
    ),
    "travel": (
        "出行与旅游",
        "入境游|酒店入住率|免签|客运量|旅游收入|客房均价|tourist arrivals|visa.free|hotel occupancy",
        "新航线和签证政策能否增加过夜消费？",
        "若人次增长但停留时间或人均消费下降，需拆开量价。",
    ),
    "food": (
        "餐饮与食品",
        "连锁餐饮|咖啡店|茶饮|外卖平台|食品安全|食品召回|food recall|restaurant sales|coffee chain",
        "门店扩张是否提升单店盈利？跟踪闭店、折扣与食品安全。",
        "若开店加快但同店下跌，净开店数不足以支持增长判断。",
    ),
    "frontier": (
        "基础科学与材料",
        "超导|量子计算|新材料|核聚变|量子通信|quantum computing|nuclear fusion|superconductor",
        "从实验室结果到规模生产还缺哪一步？核对独立复现和良率。",
        "概念验证未能复现或成本过高时，不能当作商业化。",
    ),
    "space": (
        "航天与通信",
        "低轨卫星|卫星通信|火箭发射|商业航天|satellite launch|satellite internet",
        "发射能否形成持续服务？观察在轨率和付费用户。",
        "未投运、故障或客户流失都削弱收入预期。",
    ),
    "climate": (
        "灾害与保险",
        "山火|洪灾|台风|暴雨红色|巨灾保险|wildfire|flood damage|hurricane|catastrophe insurance",
        "自然灾害是否影响产能、保险或供应链？",
        "预警与实际损失有差异，核对停工、复工及赔付。",
    ),
    "mines": (
        "资源与循环经济",
        "稀土|锂矿|铜矿|矿产出口|废旧电池|再生材料|rare earth|battery recycling|copper mine",
        "资源约束能否通过回收、替代或其他产地缓解？",
        "许可不等于产量，需核对实际投产和到货。",
    ),
    "policy": (
        "贸易规则与政治",
        "关税|反倾销|贸易谈判|议会通过|进口禁令|import ban|anti.dumping|tariff hike",
        "提案是否已进入执行？跟踪适用商品、豁免、生效日和通关。",
        "谈判表态、延期和临时豁免均可能改变结论。",
    ),
    "media": (
        "传媒与信息生态",
        "新闻业|内容审核|媒体监管|版权费|数字版权|journalism|content moderation|media ownership",
        "平台规则有没有改变创作者收入与信息可得性？",
        "政策发布后若分成和触达没有变化，需修正判断。",
    ),
    "sports": (
        "体育与线下体验",
        "运动品牌|职业联赛|赛事赞助|门票收入|体育消费|sports sponsorship|ticket sales",
        "赛事热度是否带来场馆、赞助、零售收入？",
        "免费流量和赠票不能代表有效付费。",
    ),
}
PATTERNS = {k: re.compile(v[1], re.I) for k, v in DOMAINS.items()}
SIGNAL = re.compile("首次|创纪录|罕见|意外|record high|record low|unexpected", re.I)


# Surface quoted names and multi-word proper nouns outside the fixed desks.
# A source ID is a discovery signal only, never proof of independent reporting.
NAMES = re.compile(
    r"《([^《》]{3,22})》|“([\u4e00-\u9fff]{4,14})”|\b([A-Z][a-z]{2,}(?: [A-Z][a-z]{2,}){1,2})\b"
)


def candidates(pool):
    for term, items in sorted(pool.items(), key=lambda pair: -len(pair[1])):
        if len(items) < 2:
            break
        yield {"term": term, "items": list(items.values())[:3], "sources": len(items)}


def collect(db, cutoff):
    end = datetime.combine(cutoff, time.min, SHANGHAI).astimezone(UTC).replace(tzinfo=None)
    n = NewsArticle
    rows = {k: [] for k in (*DOMAINS, "open")}
    coverage = Counter()
    seen = set()
    pool = {}
    outside = {}
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SET LOCAL statement_timeout='15s'"))
    query = (
        select(n.id, n.title, n.source, n.published_at)
        .where(
            n.duplicate_of.is_(None),
            # Link-only desks count toward source coverage but never enter the sample.
            n.source.in_(FIELD_SOURCES & LINK_ONLY_SOURCES) | eligible(n),
            n.published_at >= end - WEEK,
            n.published_at < end,
            n.fetched_at < end,
        )
        .order_by(n.published_at.desc(), n.id.desc())
        .limit(SCAN_LIMIT + 1)
    )
    truncated = False
    with db.execute(query.execution_options(yield_per=1000)) as result:
        for index, r in enumerate(result):
            if index == SCAN_LIMIT:
                truncated = True
                break
            if r.source in FIELD_SOURCES:
                coverage[r.source] += 1
            if (
                r.source in LINK_ONLY_SOURCES
                or not r.title
                or re.search(r"[；;丨｜]|日报|早报|要闻汇总", r.title)
            ):
                continue
            if len(r.title) > 240 or r.title in seen:
                continue
            record = {
                "id": r.id,
                "title": r.title,
                "source": r.source,
                "date": r.published_at.replace(tzinfo=UTC).isoformat(),
            }
            key = next(
                (k for k, rx in PATTERNS.items() if len(rows[k]) < 5 and rx.search(r.title)), None
            )
            if key is None:
                if len(outside)<60 and not any(rx.search(r.title) for rx in PATTERNS.values()):
                    outside.setdefault(r.source,record)
                for names in NAMES.findall(r.title)[:2]:
                    name = next(filter(bool, names))
                    if name not in pool and len(pool) >= 12000:
                        continue
                    group = pool.setdefault(name, {})
                    if len(group) < 30 and not any(e["title"] == r.title for e in group.values()):
                        group.setdefault(r.source, record)
            if key is None and SIGNAL.search(r.title):
                key = "open"
            if not key or len(rows[key]) >= 5:
                continue
            if any(e["source"] == r.source for e in rows[key]):
                continue
            rows[key].append(record)
            seen.add(r.title)
    rows["outside"]=list(outside.values())
    rows["emerging"] = list(candidates(pool))[:24]
    return rows, dict(coverage), truncated


def publish(db, now=None):
    cutoff = latest_cutoff(now or datetime.now(UTC))
    if db.get(OpportunityEdition, ("field", cutoff)):
        return {"written": 0, "skipped": True, "skip_reason": "already_recorded"}
    if not review.enabled() or os.getenv("RESEARCH_NOTEBOOKS") != "1":
        return {"written": 0, "skipped": True, "skip_reason": "disabled"}
    rows, coverage, truncated = collect(db, cutoff)
    from app.services.digest import indirect
    sample, issuers=indirect.prepare(db,rows["outside"])
    prior = db.get(OpportunityEdition, ("field", cutoff - WEEK))
    previous_terms = {c["term"] for c in prior.payload.get("emerging", [])} if prior else set()
    old = prior.payload["desks"] if prior else {}
    db.rollback()
    desks = {}
    checks = []
    for k, (name, _, question, risk) in DOMAINS.items():
        previous = old.get(k, {})
        desk = {
            "state": "pending",
            "name": name,
            "question": question,
            "risk": risk,
            "items": rows[k],
        }
        desks[k] = desk
        if not rows[k] or [i["title"] for i in rows[k]] == [
            i["title"] for i in previous.get("items", [])
        ]:
            desk["state"] = "unchanged" if rows[k] else "empty"
            continue
        prior_view = previous.get("finding") if previous.get("state") == "pass" else None
        if prior_view:
            desk["previous"] = {"cutoff": (cutoff - WEEK).isoformat(), "finding": prior_view}
        evidence = "\n".join(
            i["date"][:10] + " UTC " + i["source"] + " " + i["title"] for i in rows[k]
        )
        if prior_view:
            evidence += "\n上期观察（仅作比较，不能当作新证据）" + prior_view
        checks.append(
            (
                k,
                name + " · 研究问题：" + question + "\n本期原题\n" + evidence,
                question + " " + risk,
            )
        )
    # Follow new clusters as questions only. Do not invent an expert verdict.
    for cluster in rows["emerging"]:
        cluster["recurring"] = bool(prior and cluster["term"] in previous_terms)
    verdict = review.verify(checks, specialist=True)
    for item in verdict.get("checks", []):
        desk = desks[item["key"]]
        desk.update(state=item["status"], reason=item["reason"], quote=item["quote"])
        if item["status"] == "pass" and any(item["quote"] in e["title"] for e in desk["items"]):
            desk["finding"] = item["finding"]
        elif item["status"] == "pass":
            desk["state"] = "unanchored"
    # Preserve progress without copying model drafts, prompts or raw errors.
    progress = {
        "status": verdict["status"],
        "completed": len(verdict.get("checks", [])),
        "total": len(checks),
    }
    if verdict["status"] == "pending":
        progress.update(stage=verdict.get("stage"), reason=verdict.get("reason"))
        inspection = {"state": "not_started", "sample": 0, "issuers": len(issuers), "items": []}
    else:
        inspection = indirect.assess(sample, issuers)
    payload = {
        "inspection": inspection,
        "review": progress,
        "cutoff": cutoff.isoformat(),
        "due": (cutoff + WEEK).isoformat(),
        "desks": desks,
        "models": verdict.get("models", []),
        "coverage": coverage,
        "open": rows["open"],
        "emerging": rows["emerging"],
        "truncated": truncated,
    }
    db.add(OpportunityEdition(period="field", cutoff=cutoff, payload=payload))
    db.commit()
    count = sum("finding" in desk for desk in desks.values())
    return {
        "written": 1,
        "passed": count,
        **({"partial_reason": "pending_evidence"} if count < len(desks) else {}),
    }
