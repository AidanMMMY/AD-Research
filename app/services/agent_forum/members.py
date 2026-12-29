"""Versioned native research identities, independent of the provider and model."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Member:
    name: str
    focus: str
    method: str
    desks: tuple[str, ...] = ()


MEMBERS = {
    "macro": Member(
        "宏观观察员",
        "利率、就业与购买力",
        "先找变化的时间和比较基准。把名义与实际、预期与落地分开，问有没有相反的就业或价格信号。",
        ("劳动力与迁移", "消费与零售", "城市与公共服务", "灾害与保险"),
    ),
    "industry": Member(
        "产业研究员",
        "供需、渠道与库存",
        "沿着供货、渠道、终端追到付款人。找能区分压货和真实需求的反例，别把扩产当成销量。",
        (
            "汽车出海",
            "能源与电网",
            "水资源与农业",
            "资源与循环经济",
            "餐饮与食品",
            "宠物食品与医疗",
        ),
    ),
    "filings": Member(
        "财报核验员",
        "收入、利润与现金流",
        "区分意向、签约、收入和收款。材料是否支持这个报告期和合并口径？没有原表就点出要核查的科目，不能声称查过财报。",
    ),
    "technology": Member(
        "科技研究员",
        "研发、量产与采用",
        "分清实验室演示、产线良率和付费部署。指出哪一个成本或替代技术可能让判断翻转。",
        ("半导体产业链", "基础科学与材料", "航天与通信", "医美与合规"),
    ),
    "world": Member(
        "地缘观察员",
        "跨境贸易与政策执行",
        "先分提案、生效、执行，找受约束的地区和贸易环节。追问豁免或替代通道会否改变影响。",
        ("贸易规则与政治", "航运与跨境物流"),
    ),
    "culture": Member(
        "社会文化观察员",
        "文娱、生活与人群",
        "谁参与、谁没被统计？从一次热闹追到复购和留存，区分平台声量与线下行为，警惕幸存者偏差。",
        (
            "文化",
            "文化、艺术与娱乐",
            "网络文化、生活与社会",
            "传媒与信息生态",
            "体育与线下体验",
            "教育与技能",
            "出行与旅游",
            "养老与长期照护",
            "公共卫生",
        ),
    ),
    "wander": Member(
        "自由漫游者",
        "跨领域线索与例外",
        "挑一个容易被忽略的细节，试着从完全不同的行业解释它。类比只当问题，明确哪里不能类推。",
    ),
    "skeptic": Member(
        "反方研究员",
        "反例与替代解释",
        "提出另一个能解释同一标题的原因。说明什么观察能把两种解释分开，证据不够可以保留意见。",
    ),
}
EDITION = "native-1"


def lead(source):
    if source["category"] != "专题":
        return "wander"
    return next((k for k, v in MEMBERS.items() if source["label"] in v.desks), "industry")


def assign(source, history, seat, alternatives):
    """Keep the original admission/provider slot. Only change its research brief."""
    turn = len(history)
    host = history[0].get("agent_id") if history else lead(source)
    if turn == 0:
        key = host
    elif turn == 1:
        # No access to the opener's words, even when resuming a round.
        key = {
            "industry": "macro",
            "macro": "industry",
            "world": "industry",
            "technology": "industry",
            "culture": "skeptic",
            "wander": "skeptic",
        }.get(lead(source), "skeptic")
    elif turn == 2:
        key = (
            "filings"
            if lead(source) in {"industry", "macro", "technology"}
            else ("skeptic" if lead(source) == "world" else "industry")
        )
    elif turn == 3:
        if host not in MEMBERS:
            # Never retroactively claim a legacy opener as a new member.
            return {}, seat
        key = host
    else:
        # Introduce a new lens before repeating one. Avoid self-reply across the shortlist.
        histories = [history, *(h for _, h in alternatives)]
        avoid = {p.get("agent_id") for h in histories for p in (h[0], h[-1])}
        recent = [p.get("agent_id") for p in history]
        preferred = {
            "跨界观察员": "wander",
            "反方研究员": "skeptic",
            "行业研究员": "industry",
            "证据核验员": "filings",
        }[seat[0]]
        key = min(
            (k for k in MEMBERS if k not in avoid),
            key=lambda k: (recent.count(k), k != preferred, k != lead(source)),
        )
    profile = MEMBERS[key]
    identity = {"agent_id": key, "focus": profile.focus, "executor": "native", "edition": EDITION}
    task = seat[2] if turn < 4 else "只在有新角度时回帖，不要回复自己。"
    return identity, (profile.name, seat[1], task + profile.method)
