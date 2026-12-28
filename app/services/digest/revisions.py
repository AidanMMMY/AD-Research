"""Controlled corrections from the original frozen evidence. No publication on read."""

from copy import deepcopy
from datetime import date, datetime

from app.models.digest import OpportunityEdition
from app.services.digest import delivery, review
from app.services.digest.radar import SHANGHAI

ISSUE = date(2026, 12, 27)
SCOPE = {"比亚迪/马来西亚/本地制造", "长城汽车/马来西亚/渠道建设", "榴莲与冷链/东南亚/对华贸易"}


def current_edition(db, period, cutoff):
    if period == "week" and cutoff == ISSUE:
        newer = db.get(OpportunityEdition, ("week_v2", cutoff))
        if newer and newer.payload["review"]["status"] == "passed":
            return newer
    return db.get(OpportunityEdition, (period, cutoff))


def correct_issue(db):
    original = db.get(OpportunityEdition, ("week", ISSUE))
    if (
        not original
        or original.payload["review"]["status"] != "held"
        or db.get(OpportunityEdition, ("week_v2", ISSUE))
    ):
        return "skipped"
    payload = deepcopy(original.payload)
    db.rollback()
    checks = {r["key"]: r["status"] for r in payload["review"]["checks"]}
    topics = [
        t
        for i, t in enumerate(payload["topics"], 1)
        if t["key"] in SCOPE and checks.get(f"T{i}") == "pass"
    ]
    if {t["key"] for t in topics} != SCOPE:
        return "scope_changed"
    payload.update(
        topics=topics,
        version=2,
        focus="马来西亚",
        overview_keys=[t["key"] for t in topics if "/马来西亚/" in t["key"]],
        headline="马来西亚车市 · 区分组装计划与渠道开业",
        summary="据当地报道，比亚迪计划在马来西亚开展本地组装。长城汽车的居銮网点已于 12 月 6 日开业。两者都不能证明本周新增订单或当地需求增长。",
        correction="保留三项有来源核对记录的主题。印度报道标题使用交付、内文使用出口，撤下该数量。专利、诉讼和上市预告缺少进一步证据，移入原版待核。",
    )
    payload["review"] = review.review_radar(payload)
    db.add(OpportunityEdition(period="week_v2", cutoff=ISSUE, payload=payload))
    if (
        datetime.now(SHANGHAI).date() == ISSUE
        and not payload.get("archive")
        and review.kimi_review.approved(payload["review"])
        and not payload["review"].get("coverage_gap")
    ):
        delivery.enqueue(db, "week", ISSUE)
    db.commit()
    return payload["review"]["status"]
