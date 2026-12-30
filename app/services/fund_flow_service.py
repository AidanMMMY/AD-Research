"""A 股资金流读 service (Fund Flow read service)。

只读 4 张资金流表 + 综合信号表，对外暴露按 ts_code / sector_name /
trade_date 维度的查询。

API 路由层通过 ``app/api/v1/fund_flow.py`` 调用本 service。
"""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Date,
    Row,
    and_,
    case,
    column,
    func,
    literal,
    or_,
    select,
    true,
    tuple_,
    values,
)
from sqlalchemy.orm import Session

from app.core.calendar import CalendarCoverageError, is_trading_day, previous_trading_day
from app.data.lhb import compare_daily, disclosure_window
from app.data.pipelines.fund_flow import FundFlowPipeline, _shanghai_today
from app.models.etf import ETFCorporateAction, ETFInfo
from app.models.fund_flow import (
    EtfFundFlow,
    FlowSignal,
    IndividualFundFlow,
    MarketFundFlow,
    SectorFundFlow,
)
from app.models.microstructure import LhbRecord

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 1. 个股资金流
# ---------------------------------------------------------------------------


def _named_rows(db: Session, rows, serialize):
    # Bound the join to a single page. Unmatched exchange codes remain unnamed.
    if not rows:
        return []
    names = {
        code: next((v.strip() for v in (zh, en) if v and v.strip() not in ("", code)), None)
        for code, zh, en in db.execute(
            select(ETFInfo.code, ETFInfo.name_zh, ETFInfo.name)
            .where(ETFInfo.code.in_({r.ts_code for r in rows}))
        )
    }
    return [dict(serialize(r), name=names.get(r.ts_code)) for r in rows]


def list_individual(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 20,
    trade_date: date | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    ts_code: str | None = None,
    market: str | None = None,
    sort: str = "-main_net_inflow",
    limit: int | None = None,
) -> dict[str, Any]:
    """分页查询个股资金流。``sort`` 支持 ``main_net_inflow`` / ``-main_net_inflow`` / ``trade_date``。

    当 ``ts_code`` 提供时,返回该股票所有 trade_date 的历史 (按日期降序)。
    当未指定任何日期参数且未指定个股时，默认取该表最新交易日，保证首屏为当日数据。
    """
    page = max(1, page)
    page_size = max(1, min(100, page_size))
    sort_col, sort_dir = _parse_sort(sort, default_col="main_net_inflow", model=IndividualFundFlow)

    # 未指定日期/个股时，默认使用最新交易日（避免首屏返回全历史）
    if not trade_date and not start_date and not end_date and not ts_code:
        trade_date = _latest_trade_date(db, IndividualFundFlow)

    usable = ~IndividualFundFlow.unverified_snapshot()
    stmt = select(IndividualFundFlow).where(usable)
    count_stmt = select(func.count(IndividualFundFlow.id)).where(usable)

    if ts_code:
        stmt = stmt.where(IndividualFundFlow.ts_code == ts_code)
        count_stmt = count_stmt.where(IndividualFundFlow.ts_code == ts_code)
    if market:
        market_filter = _market_filter_for(IndividualFundFlow, market)
        if market_filter is not None:
            stmt = stmt.where(market_filter)
            count_stmt = count_stmt.where(market_filter)
    if trade_date:
        stmt = stmt.where(IndividualFundFlow.trade_date == trade_date)
        count_stmt = count_stmt.where(IndividualFundFlow.trade_date == trade_date)
    if start_date:
        stmt = stmt.where(IndividualFundFlow.trade_date >= start_date)
        count_stmt = count_stmt.where(IndividualFundFlow.trade_date >= start_date)
    if end_date:
        stmt = stmt.where(IndividualFundFlow.trade_date <= end_date)
        count_stmt = count_stmt.where(IndividualFundFlow.trade_date <= end_date)

    stmt = stmt.order_by(
        (sort_col.desc() if sort_dir == "desc" else sort_col.asc()).nulls_last(),
        IndividualFundFlow.ts_code,
        IndividualFundFlow.trade_date.desc(),
    )

    if limit is not None:
        stmt = stmt.limit(limit)
        total = db.execute(count_stmt).scalar() or 0
        rows = db.execute(stmt).scalars().all()
        return {
            "items": _named_rows(db, rows, _individual_to_dict),
            "total": int(total),
            "page": 1,
            "page_size": len(rows),
        }

    total = db.execute(count_stmt).scalar() or 0
    rows = db.execute(
        stmt.offset((page - 1) * page_size).limit(page_size)
    ).scalars().all()

    return {
        "items": _named_rows(db, rows, _individual_to_dict),
        "total": int(total),
        "page": page,
        "page_size": page_size,
    }


# ---------------------------------------------------------------------------
# 2. 板块资金流
# ---------------------------------------------------------------------------


def list_sector(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 20,
    trade_date: date | None = None,
    sector_type: str | None = None,
    sector_name: str | None = None,
    sort: str = "-main_net_inflow",
) -> dict[str, Any]:
    """分页查询板块资金流。``sector_type`` = 行业/概念/地域。"""
    page = max(1, page)
    page_size = max(1, min(100, page_size))
    sort_col, sort_dir = _parse_sort(sort, default_col="main_net_inflow", model=SectorFundFlow)

    # 未指定交易日时，默认取板块资金流最新交易日
    if not trade_date:
        trade_date = _latest_trade_date(db, SectorFundFlow)

    stmt = select(SectorFundFlow)
    count_stmt = select(func.count(SectorFundFlow.id))

    if sector_name:
        stmt = stmt.where(SectorFundFlow.sector_name == sector_name)
        count_stmt = count_stmt.where(SectorFundFlow.sector_name == sector_name)
    if sector_type:
        stmt = stmt.where(SectorFundFlow.sector_type == sector_type)
        count_stmt = count_stmt.where(SectorFundFlow.sector_type == sector_type)
    if trade_date:
        stmt = stmt.where(SectorFundFlow.trade_date == trade_date)
        count_stmt = count_stmt.where(SectorFundFlow.trade_date == trade_date)

    stmt = stmt.order_by(
        sort_col.desc() if sort_dir == "desc" else sort_col.asc()
    )

    total = db.execute(count_stmt).scalar() or 0
    rows = db.execute(
        stmt.offset((page - 1) * page_size).limit(page_size)
    ).scalars().all()

    return {
        "items": [_sector_to_dict(r) for r in rows],
        "total": int(total),
        "page": page,
        "page_size": page_size,
    }


# ---------------------------------------------------------------------------
# 3. 大盘资金流
# ---------------------------------------------------------------------------


def list_market(
    db: Session,
    *,
    trade_date: date | None = None,
    days: int = 30,
) -> dict[str, Any]:
    """从 ``market_fund_flow`` 读取大盘资金流。

    返回 ``market='ALL'``（沪深整体，来自 akshare）以及派生的
    ``market='SH'`` / ``market='SZ'`` 净流入。
    当未指定日期时，按最新独立汇总或可验证沪深个股样本择日。
    """
    _ = days  # 保留参数以兼容旧契约；实际按日期查询

    flow = IndividualFundFlow
    suspect = flow.unverified_snapshot()
    if not trade_date:
        # A missing upstream ALL quote must not pin both local samples to yesterday.
        # Seek only newer rows and use one common date for all three amounts.
        cutoff = _shanghai_today()
        trade_date = db.scalar(
            select(func.max(MarketFundFlow.trade_date)).where(MarketFundFlow.trade_date <= cutoff)
        )
        if trade_date != cutoff:
            recent = select(flow.trade_date).where(
                flow.trade_date <= cutoff,
                flow.main_net_inflow.is_not(None),
                ~suspect,
                or_(flow.ts_code.endswith(".SH"), flow.ts_code.endswith(".SZ")),
            )
            if trade_date:
                recent = recent.where(flow.trade_date > trade_date)
            trade_date = db.scalar(recent.order_by(flow.trade_date.desc()).limit(1)) or trade_date

    if not trade_date:
        return {"items": [], "total": 0}

    rows = (
        db.execute(
            select(MarketFundFlow).where(MarketFundFlow.trade_date == trade_date)
        )
        .scalars()
        .all()
    )
    by_market: dict[str, MarketFundFlow] = {r.market: r for r in rows}

    # Recalculate derived amounts and counts from the same set of observations.
    # Reading a stored subtotal plus a later row count can imply false coverage.
    sample = db.execute(
        select(
            func.count(flow.id).filter(suspect).label("excluded"),
            *(
                fn(flow.main_net_inflow)
                .filter(~suspect, flow.ts_code.endswith("." + exchange.upper()))
                .label(f"{exchange}_{name}")
                for exchange in ("sh", "sz")
                for name, fn in (("count", func.count), ("amount", func.sum))
            )
        ).where(flow.trade_date == trade_date)
    ).one()
    total = by_market.get("ALL")
    item = {
        "trade_date": trade_date.isoformat(),
        "excluded_count": sample.excluded,
        "total_main_net_inflow": _to_float(total.main_net_inflow if total else None),
        "total_main_net_pct": _to_float(total.main_net_pct if total else None),
    }
    for key in ("sh", "sz"):
        direct = by_market.get(key.upper())
        if direct is not None and direct.source != "derived":
            item[f"{key}_sample_count"] = None
            item[f"{key}_main_net_inflow"] = _to_float(direct.main_net_inflow)
            item[f"{key}_main_net_pct"] = _to_float(direct.main_net_pct)
        else:
            item[f"{key}_sample_count"] = getattr(sample, f"{key}_count")
            item[f"{key}_main_net_inflow"] = _to_float(getattr(sample, f"{key}_amount"))
            item[f"{key}_main_net_pct"] = None
    return {"items": [item], "total": 1}


# ---------------------------------------------------------------------------
# 4. ETF 资金流
# ---------------------------------------------------------------------------


def _etf_prior(day: date) -> date | None:
    try:
        return previous_trading_day(day) if is_trading_day(day) else None
    except CalendarCoverageError:
        # Preserve the original observations while withholding unverifiable changes.
        return None


def _etf_observations(db: Session, trade_date: date | None, ts_code: str | None):
    """Project only supported changes before coverage, ranking and pagination.

    Historical estimates may span multiple sessions. Never substitute an older
    non-null observation, recalculate missing fields, or mutate a mapped row.
    """
    table = EtfFundFlow.__table__
    current = table.c
    prior = table.alias("prior_etf")
    source = table
    if trade_date:
        previous = literal(_etf_prior(trade_date), type_=Date)
    elif ts_code:
        # A single indexed projection for one instrument's history. A lag on
        # available rows could jump across a missing trading day.
        days = db.scalars(select(current.trade_date).where(current.ts_code == ts_code))
        pairs = [(day, base) for day in days if (base := _etf_prior(day))]
        if pairs:
            calendar = values(column("day", Date), column("base", Date)).data(pairs).cte("sessions")
            source = table.outerjoin(calendar, calendar.c.day == current.trade_date)
            previous = calendar.c.base
        else:
            previous = literal(None, type_=Date)
    else:
        return None

    source = source.outerjoin(
        prior, and_(prior.c.ts_code == current.ts_code, prior.c.trade_date == previous)
    )
    action = ETFCorporateAction
    unit_change = (
        select(action.id)
        .where(
            action.etf_code == current.ts_code,
            action.action_date > previous,
            action.action_date <= current.trade_date,
            action.action_type.in_(("split", "reverse_split")),
        )
        .correlate_except(action)
        .exists()
    )
    delta = current.shares_outstanding - prior.c.shares_outstanding
    tolerance = Decimal("0.01")
    valid_change = and_(
        current.shares_outstanding > 0,
        prior.c.shares_outstanding > 0,
        func.abs(current.shares_change - delta) <= tolerance,
        ~unit_change,
    )
    valid_estimate = and_(
        valid_change,
        current.price > 0,
        func.abs(current.inferred_net_inflow - delta * current.price) <= tolerance,
    )
    stmt = select(
        current.id, current.ts_code, current.trade_date, current.price, current.net_value,
        current.premium_rate, current.shares_outstanding, current.turnover,
        case((valid_change, current.shares_change)).label("shares_change"),
        case((valid_estimate, current.inferred_net_inflow)).label("inferred_net_inflow"),
        current.inferred_net_inflow.is_not(None).label("stored_estimate"),
    ).select_from(source)
    if ts_code:
        stmt = stmt.where(current.ts_code == ts_code)
    if trade_date:
        stmt = stmt.where(current.trade_date == trade_date)
    return stmt.cte("verified_etf")


def list_etf(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 20,
    trade_date: date | None = None,
    ts_code: str | None = None,
    sort: str = "-inferred_net_inflow",
) -> dict[str, Any]:
    page = max(1, page)
    page_size = max(1, min(100, page_size))
    sort_col, sort_dir = _parse_sort(sort, default_col="inferred_net_inflow", model=EtfFundFlow)

    # 未指定日期/ETF 时，默认取 ETF 资金流最新交易日
    if not trade_date and not ts_code:
        trade_date = _latest_trade_date(db, EtfFundFlow)

    checked = _etf_observations(db, trade_date, ts_code)
    if checked is None:
        return {
            "items": [], "coverage": {"shares": 0, "estimates": 0, "premiums": 0},
            "total": 0, "page": page, "page_size": page_size,
        }

    def ordering(fields):
        key = fields[sort_col.key]
        return (
            (key.desc() if sort_dir == "desc" else key.asc()).nulls_last(),
            fields.ts_code,
            fields.trade_date.desc(),
        )

    # Both projections read the same restricted CTE. Keep counts on an empty page.
    c = checked.c
    summary = select(
        func.count(c.id).label("total"),
        func.count(c.shares_outstanding).filter(c.shares_outstanding > 0).label("shares"),
        func.count(c.inferred_net_inflow).label("estimates"),
        func.count(c.premium_rate).label("premiums"),
        func.count(c.id).filter(c.stored_estimate, c.inferred_net_inflow.is_(None)).label("held"),
    ).subquery()
    part = (
        select(checked).order_by(*ordering(c)).offset((page - 1) * page_size).limit(page_size)
    ).subquery()
    rows = db.execute(
        select(part, summary).select_from(summary.outerjoin(part, true())).order_by(*ordering(part.c))
    ).all()
    stats = rows[0]
    coverage = {"shares": stats.shares, "estimates": stats.estimates, "premiums": stats.premiums}
    if stats.held:
        coverage["withheld_estimates"] = stats.held
    return {
        "items": _named_rows(db, [r for r in rows if r.id is not None], _etf_to_dict),
        "coverage": coverage,
        "total": stats.total,
        "page": page,
        "page_size": page_size,
    }


# ---------------------------------------------------------------------------
# 5. 综合资金信号
# ---------------------------------------------------------------------------


def list_signals(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 20,
    trade_date: date | None = None,
    ts_code: str | None = None,
    min_score: float | None = None,
    max_score: float | None = None,
    sort: str = "-composite_score",
    guard_ranking: bool = False,
) -> dict[str, Any]:
    page = max(1, page)
    page_size = max(1, min(100, page_size))
    sort_col, sort_dir = _parse_sort(sort, default_col="composite_score", model=FlowSignal)

    # 未指定日期/个股时，默认取综合信号最新交易日
    if not trade_date and not ts_code:
        trade_date = _latest_trade_date(db, FlowSignal)

    # Keep missing names in the ranking. Never infer an exchange from a numeric prefix.
    stmt = select(FlowSignal, ETFInfo.name_zh, ETFInfo.name).outerjoin(
        ETFInfo, ETFInfo.code == FlowSignal.ts_code
    )
    # A score that consumed the same unverified value cannot be ranked
    # alongside reliable scores. Match key, date *and* value before exclusion.
    suspect = (
        select(IndividualFundFlow.id)
        .where(
            IndividualFundFlow.trade_date == FlowSignal.trade_date,
            IndividualFundFlow.ts_code == FlowSignal.ts_code,
            IndividualFundFlow.main_net_inflow == FlowSignal.main_net_inflow,
            IndividualFundFlow.unverified_snapshot(),
        )
        .exists()
    )
    # Quarantine legacy 920xxx.SH rows without rewriting historical evidence.
    verified_code = ~FlowSignal.ts_code.like("920___.SH")
    stmt = stmt.where(~suspect, verified_code)
    count_stmt = select(
        func.count(FlowSignal.id),
        func.count(FlowSignal.main_net_inflow),
        func.count(FlowSignal.margin_net_change),
        func.count(FlowSignal.shareholder_count_change),
        func.count(FlowSignal.lhb_net_buy),
        func.count(FlowSignal.block_trade_net),
    ).where(~suspect, verified_code)

    if ts_code:
        stmt = stmt.where(FlowSignal.ts_code == ts_code)
        count_stmt = count_stmt.where(FlowSignal.ts_code == ts_code)
    if trade_date:
        stmt = stmt.where(FlowSignal.trade_date == trade_date)
        count_stmt = count_stmt.where(FlowSignal.trade_date == trade_date)
    if min_score is not None:
        stmt = stmt.where(FlowSignal.composite_score >= min_score)
        count_stmt = count_stmt.where(FlowSignal.composite_score >= min_score)
    if max_score is not None:
        stmt = stmt.where(FlowSignal.composite_score <= max_score)
        count_stmt = count_stmt.where(FlowSignal.composite_score <= max_score)

    # Same filters as the list, across every page. Zero is a valid measured amount.
    total, main, margin, shareholder, lhb, block = db.execute(count_stmt).one()
    unranked = bool(
        guard_ranking and total and not main and not margin
        and not ts_code and sort_col is FlowSignal.composite_score
    )
    if unranked:
        # Without either broad input, only sparse event evidence remains.
        sort_col, sort_dir = FlowSignal.ts_code, "asc"
    stmt = stmt.order_by(
        (sort_col.desc() if sort_dir == "desc" else sort_col.asc()).nulls_last(),
        FlowSignal.ts_code,
        FlowSignal.trade_date.desc(),
    )
    rows = db.execute(stmt.offset((page - 1) * page_size).limit(page_size)).all()
    # Link only this result page, using the complete exchange code and trading date.
    # An absent key is different from a disclosure without a usable daily value.
    keys = [(r.trade_date, r.ts_code) for r, _, _ in rows if r.lhb_net_buy is not None]
    daily = {}
    if keys:
        disclosures = select(
            LhbRecord.trade_date, LhbRecord.ts_code, LhbRecord.reason, LhbRecord.lhb_net_amount
        ).where(tuple_(LhbRecord.trade_date, LhbRecord.ts_code).in_(keys))
        for day, code, reason, amount in db.execute(disclosures):
            values = daily.setdefault((day, code), set())
            if amount is not None and disclosure_window(reason) == "daily":
                values.add(amount)
    items = []
    for signal, name_zh, name in rows:
        label = next(
            (n.strip() for n in (name_zh, name) if n and n.strip() not in ("", signal.ts_code)),
            None,
        )
        evidence = None
        if signal.lhb_net_buy is not None:
            evidence = compare_daily(signal.lhb_net_buy, daily.get((signal.trade_date, signal.ts_code)))
        items.append({**_signal_to_dict(signal), "name": label, "lhb_evidence": evidence})

    return {
        "items": items,
        "total": int(total),
        "signal_coverage": {
            "main": main, "margin": margin, "shareholder": shareholder,
            "lhb": lhb, "block": block,
        },
        "ranking_paused": unranked,
        "page": page,
        "page_size": page_size,
    }


def run_fund_flow_refresh(db: Session, target_date: date | None = None) -> dict[str, Any]:
    """手动触发资金流日刷 (admin endpoint)。"""
    pipeline = FundFlowPipeline(db, target_date=target_date or date.today())
    result = pipeline.run_with_retry(max_attempts=1)
    return {
        "success": result.success,
        "records": result.records,
        "warnings": result.warnings,
        "error": result.error,
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _latest_trade_date(db: Session, model: type) -> date | None:
    """获取指定资金流表最新交易日；无数据时返回 None。"""
    return db.execute(select(func.max(model.trade_date))).scalar()


def _market_filter_for(model: type[IndividualFundFlow], market: str) -> Any | None:
    """根据市场/板块标签生成 ts_code 过滤条件；不支持的标签返回 None。

    支持中文标签与短代码：
    - SH / 沪市      -> 后缀 .SH
    - SZ / 深市      -> 后缀 .SZ
    - CYB / 创业板   -> 前缀 300 / 301
    - KCB / 科创板   -> 前缀 688
    - BJ / 北交所    -> 前缀 8 / 43 / 83 / 87
    """
    # 后缀匹配：沪市 / 深市
    suffix_map = {
        "SH": ".SH",
        "沪市": ".SH",
        "SZ": ".SZ",
        "深市": ".SZ",
    }
    # 前缀匹配：创业板 / 科创板 / 北交所
    prefix_map = {
        "CYB": ["300", "301"],
        "创业板": ["300", "301"],
        "KCB": ["688"],
        "科创板": ["688"],
        "BJ": ["8", "43", "83", "87"],
        "北交所": ["8", "43", "83", "87"],
    }
    if market in suffix_map:
        return model.ts_code.endswith(suffix_map[market])
    if market in prefix_map:
        return or_(*[model.ts_code.startswith(p) for p in prefix_map[market]])
    return None


def _parse_sort(sort: str, default_col: str, model: Any) -> tuple[Any, str]:
    """解析 ``-main_net_inflow`` / ``main_net_inflow`` 风格的 sort 参数。

    必须传 ``model``（当前查询的 ORM 类）：列名到多张表的映射里取
    属于本表的那一列。2026-08-05 P0：旧实现取字典第一个非空列，
    ``main_net_inflow`` 永远返回 ``IndividualFundFlow`` 的列，导致
    /fund-flow/sector 默认排序必 500（missing FROM-clause entry for
    table "individual_fund_flow"）；``ts_code`` / 兜底 ``trade_date``
    同样踩坑。
    """

    if not sort:
        sort = f"-{default_col}"
    sort_dir = "asc"
    col_name = sort
    if sort.startswith("-"):
        sort_dir = "desc"
        col_name = sort[1:]

    col_map = {
        "trade_date": {
            IndividualFundFlow: IndividualFundFlow.trade_date,
            SectorFundFlow: SectorFundFlow.trade_date,
            EtfFundFlow: EtfFundFlow.trade_date,
            FlowSignal: FlowSignal.trade_date,
        },
        "main_net_inflow": {
            IndividualFundFlow: IndividualFundFlow.main_net_inflow,
            SectorFundFlow: SectorFundFlow.main_net_inflow,
            FlowSignal: FlowSignal.main_net_inflow,
        },
        "inferred_net_inflow": {EtfFundFlow: EtfFundFlow.inferred_net_inflow},
        "composite_score": {FlowSignal: FlowSignal.composite_score},
        "ts_code": {
            IndividualFundFlow: IndividualFundFlow.ts_code,
            EtfFundFlow: EtfFundFlow.ts_code,
            FlowSignal: FlowSignal.ts_code,
        },
        # ETF-only fields. Without these, sorting by `-premium_rate` /
        # `-net_value` / `-shares_change` falls back to ``IndividualFundFlow``
        # and produces ``UndefinedTable: individual_fund_flow`` SQL errors
        # when the active query is on the ETF table (review-fund-flow P0).
        "premium_rate": {EtfFundFlow: EtfFundFlow.premium_rate},
        "net_value": {EtfFundFlow: EtfFundFlow.net_value},
        "shares_change": {EtfFundFlow: EtfFundFlow.shares_change},
        "shares_outstanding": {EtfFundFlow: EtfFundFlow.shares_outstanding},
        "price": {EtfFundFlow: EtfFundFlow.price},
        "turnover": {EtfFundFlow: EtfFundFlow.turnover},
    }
    table_map = col_map.get(col_name)
    if table_map and model in table_map:
        return table_map[model], sort_dir
    # 列名不存在或不属于当前表：兜底本表 trade_date 降序（绝不跨表取列）
    return model.trade_date, "desc"


def _to_float(v: Any) -> float | None:
    if v is None:
        return None
    return float(v)


def _individual_to_dict(r: IndividualFundFlow) -> dict[str, Any]:
    return {
        "id": r.id,
        "ts_code": r.ts_code,
        "trade_date": r.trade_date.isoformat() if r.trade_date else None,
        "main_net_inflow": _to_float(r.main_net_inflow),
        "main_net_pct": _to_float(r.main_net_pct),
        "super_large_net": _to_float(r.super_large_net),
        "super_large_pct": _to_float(r.super_large_pct),
        "large_net": _to_float(r.large_net),
        "large_pct": _to_float(r.large_pct),
        "medium_net": _to_float(r.medium_net),
        "medium_pct": _to_float(r.medium_pct),
        "small_net": _to_float(r.small_net),
        "small_pct": _to_float(r.small_pct),
        "source": r.source,
        "fetched_at": r.fetched_at.isoformat() if r.fetched_at else None,
    }


def _sector_to_dict(r: SectorFundFlow) -> dict[str, Any]:
    return {
        "id": r.id,
        "sector_name": r.sector_name,
        "sector_type": r.sector_type,
        "trade_date": r.trade_date.isoformat() if r.trade_date else None,
        "main_net_inflow": _to_float(r.main_net_inflow),
        "main_net_pct": _to_float(r.main_net_pct),
        "super_large_net": _to_float(r.super_large_net),
        "large_net": _to_float(r.large_net),
        "leading_stock": r.leading_stock,
    }


def _etf_to_dict(r: Row) -> dict[str, Any]:
    return {
        "id": r.id,
        "ts_code": r.ts_code,
        "trade_date": r.trade_date.isoformat() if r.trade_date else None,
        "price": _to_float(r.price),
        "net_value": _to_float(r.net_value),
        "premium_rate": _to_float(r.premium_rate),
        "shares_outstanding": _to_float(r.shares_outstanding),
        "shares_change": _to_float(r.shares_change),
        "turnover": _to_float(r.turnover),
        "inferred_net_inflow": _to_float(r.inferred_net_inflow),
    }


def _signal_to_dict(r: FlowSignal) -> dict[str, Any]:
    # Maintain a numeric-only contribution map for established clients.
    breakdown = dict(r.score_breakdown or {})
    method_version = breakdown.pop("method_version", None)
    notice_date = breakdown.pop("shareholder_notice_date", None)
    return {
        "id": r.id,
        "ts_code": r.ts_code,
        "trade_date": r.trade_date.isoformat() if r.trade_date else None,
        "main_net_inflow": _to_float(r.main_net_inflow),
        "margin_net_change": _to_float(r.margin_net_change),
        "lhb_net_buy": _to_float(r.lhb_net_buy),
        "shareholder_count_change": _to_float(r.shareholder_count_change),
        "ah_premium": _to_float(r.ah_premium),
        "block_trade_net": _to_float(r.block_trade_net),
        "composite_score": _to_float(r.composite_score),
        "score_breakdown": breakdown if r.score_breakdown is not None else None,
        "method_version": method_version,
        "shareholder_notice_date": notice_date,
    }
