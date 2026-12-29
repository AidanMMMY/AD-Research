"""Frozen weekly research. Only local, dated observations enter either cohort."""

from collections import Counter
from datetime import UTC, date, datetime, timedelta
from math import isfinite, sqrt
from zoneinfo import ZoneInfo

from sqlalchemy import Float, cast, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.core.calendar import get_trading_dates
from app.core.us_calendar import is_closed
from app.models.discovery_edition import DiscoveryEdition
from app.models.etf import ETFCorporateAction, ETFInfo
from app.models.etf import InstrumentDailyBar as Bar

SHANGHAI = ZoneInfo("Asia/Shanghai")
MARKETS = ("A股", "US")
RULE = "price-path-v1"
LIMIT = 25


def previous_week(now: datetime) -> date:
    if now.tzinfo is None:
        raise ValueError("timezone required")
    today = now.astimezone(SHANGHAI).date()
    return today - timedelta(days=today.weekday() + 7)


def sessions(market: str, week: date) -> list[date]:
    end = week + timedelta(days=6)
    if market == "US":
        if end.year not in (2026, 2027, 2028):
            raise ValueError("US calendar outside coverage")
        days = [end - timedelta(days=i) for i in reversed(range(140))]
        days = [d for d in days if not is_closed(d)]
    else:
        days = get_trading_dates(end - timedelta(days=139), end)
    if len(days) < 64:
        raise ValueError("calendar incomplete")
    return days[-64:] if days[-1] >= week else []


def metrics(values: list[float]) -> dict | None:
    if len(values) != 64 or any(v <= 0 or not isfinite(v) for v in values):
        return None
    daily = [cur / prev - 1 for prev, cur in zip(values[:-1], values[1:], strict=True)]
    if max(map(abs, daily)) > 0.35:
        return None
    average = sum(daily[-60:]) / 60
    vol = sqrt(sum((r - average) ** 2 for r in daily[-60:]) * 252 / 59)
    if vol < 1e-9:
        return None
    high = values[0]
    drawdown = 0.0
    for price in values:
        high = max(high, price)
        drawdown = min(drawdown, price / high - 1)
    return {
        "month": values[-1] / values[-22] - 1,
        "quarter": values[-1] / values[0] - 1,
        "volatility": vol,
        "drawdown": drawdown,
        "without_best": (values[-1] / values[0]) / (1 + max(daily)) - 1,
        "below_peak": values[-1] / high - 1,
    }


def select_stories(rows: list[dict]) -> list[dict]:
    """Two disjoint perspectives. Equal volatility receives the same percentile."""
    rows.sort(key=lambda item: item["volatility"])
    for i, row in enumerate(rows):
        if i == 0 or row["volatility"] != rows[i - 1]["volatility"]:
            rank = i / max(1, len(rows) - 1)
        row["percentile"] = rank
    steady = [r for r in rows if r["percentile"] < 0.5 and r["month"] > 0 and r["quarter"] > 0]
    steady.sort(key=lambda r: (-r["quarter"], -r["month"], r["code"]))
    recovery = [r for r in rows if r["drawdown"] <= -0.1 and r["month"] > 0 and r["quarter"] < 0]
    recovery.sort(key=lambda r: (-r["month"], -r["quarter"], r["code"]))
    return [
        {
            "id": "steady",
            "title": "上涨时，哪些股票的波动相对较低？",
            "rule": "21、63 期收益均为正，60 期年化波动升序百分位低于 50%。按 63 期收益、21 期收益降序，再按代码升序。",
            "question": "若去掉涨幅最大的一天，趋势还成立吗？低波动仅限本期样本内比较。",
            "qualified": len(steady),
            "items": steady[:LIMIT],
        },
        {
            "id": "recovery",
            "title": "跌得深，最近的反弹修复了多少？",
            "rule": "区间最大回撤至少 10%，63 期收益仍为负、21 期收益为正。按 21 期收益、63 期收益降序，再按代码升序。",
            "question": "离区间最高收盘价还有多远？价格反弹不能证明经营已改善。",
            "qualified": len(recovery),
            "items": recovery[:LIMIT],
        },
    ]


def build(db: Session, market: str, week: date) -> dict:
    days = sessions(market, week)
    universe = {
        code: zh or name
        for code, zh, name in db.execute(
            select(ETFInfo.code, ETFInfo.name_zh, ETFInfo.name).where(
                ETFInfo.market == market,
                ETFInfo.instrument_type == "STOCK",
                ETFInfo.status == "active",
            )
        )
    }
    records = []
    excluded = Counter()
    coverage = dict.fromkeys(days, 0)
    if days:
        actions = set(
            db.scalars(
                select(ETFCorporateAction.etf_code).where(
                    ETFCorporateAction.action_date.between(days[0], days[-1])
                )
            )
        )
        codes = sorted(universe)
        for start in range(0, len(codes), 200):
            batch = codes[start : start + 200]
            grouped = {code: [] for code in batch}
            stmt = (
                select(
                    Bar.etf_code,
                    Bar.trade_date,
                    cast(Bar.close, Float),
                    cast(Bar.adj_factor, Float),
                )
                .where(
                    Bar.etf_code.in_(batch),
                    Bar.trade_date.in_(days),
                    Bar.is_synthetic.is_(False),
                    Bar.close > 0,
                    Bar.volume > 0,
                    Bar.adj_factor > 0,
                )
                .order_by(Bar.etf_code, Bar.trade_date)
            )
            for code, day, close, factor in db.execute(stmt):
                coverage[day] += 1
                grouped[code].append((close, factor))
            for code, observations in grouped.items():
                if len(observations) != 64:
                    excluded["缺有效量价或因子"] += 1
                    continue
                if code in actions:
                    excluded["有公司行动待复核"] += 1
                    continue
                last_factor = observations[-1][1]
                values = [c * f / last_factor for c, f in observations]
                result = metrics(values)
                if not result:
                    excluded["异常跳变或无波动"] += 1
                    continue
                records.append(
                    {
                        "code": code,
                        "name": universe[code],
                        "window": [round(value, 6) for value in values],
                        **result,
                    }
                )
    # Insufficient breadth makes a percentile particularly misleading.
    reason = None
    gaps = [day.isoformat() for day, count in coverage.items() if not count]
    if not days:
        reason = "该市场本周休市"
    elif not universe:
        reason = "缺少活跃股票目录，暂停排名"
    elif gaps:
        listed = "、".join(gaps[:8]) + (" 等" if len(gaps) > 8 else "")
        reason = f"{len(gaps)} 个交易日全体样本缺有效量价或因子（{listed}），暂停排名"
    elif len(records) < 10 or len(records) * 2 < len(universe):
        reason = "可比较样本不足 10 只或不足目录一半，暂停排名"
    return {
        "version": RULE,
        "universe": len(universe),
        "eligible": len(records),
        "excluded": dict(excluded),
        "reason": reason,
        "dates": [d.isoformat() for d in days],
        "valid_bars_by_date": {day.isoformat(): count for day, count in coverage.items()},
        "method": "取刊发时平台活跃股票，限同市场连续 64 个真实交易日，成交量、收盘价及因子均为正。以末日因子归一化，剔除已登记公司行动、单日绝对涨跌超过 35% 或无波动样本。波动用最近 60 个日收益的样本标准差乘 √252，并列同百分位。每栏最多 25 只。",
        "source": "平台日线和公司行动表 · 当期冻结。因子可能为默认值，未登记的公司行动仍需核实。未计费用、汇率与交易约束。",
        "stories": [] if reason else select_stories(records),
    }


def _publish_market(db: Session, market: str, now: datetime, *, require_ready: bool) -> int:
    week = previous_week(now)
    if db.scalar(select(DiscoveryEdition.market).filter_by(market=market, week=week)):
        return 0
    data = build(db, market, week)
    if require_ready and data["reason"]:
        raise ValueError(data["reason"])
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    stmt = (
        insert(DiscoveryEdition)
        .values(market=market, week=week, published_at=now, content=data)
        .on_conflict_do_nothing(index_elements=["market", "week"])
    )
    return db.execute(stmt).rowcount


def publish_missing(db: Session, market: str, week: date, *, now: datetime) -> int:
    """Manual catch-up only. Keep incomplete drafts out of the immutable archive."""
    if market not in MARKETS or week != previous_week(now):
        raise ValueError("only the latest completed week can be published")
    return _publish_market(db, market, now, require_ready=True)


def publish_weekly(db: Session, *, now: datetime | None = None) -> int:
    """Scheduled publication also archives explicit no-ranking reasons."""
    now = now or datetime.now(UTC)
    return sum(_publish_market(db, market, now, require_ready=False) for market in MARKETS)
