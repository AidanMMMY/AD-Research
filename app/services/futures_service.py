"""Service layer for futures contracts and daily bars.

Provides helpers that wrap the FuturesContract and FuturesDailyBar
ORM models behind the schemas consumed by the API layer. The heavy
ETL work is in ``app.data.pipelines.futures`` - this module is for
on-demand lookups used by the API.
"""

import logging
import re
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import and_, case, desc, func, or_, select
from sqlalchemy.orm import Session

from app.models.futures import (
    EXCHANGE_LABELS,
    PRODUCT_LABELS,
    FuturesContract,
    FuturesDailyBar,
)
from app.schemas.futures import (
    FuturesContractOut,
    FuturesDailyBarListResponse,
    FuturesDailyBarOut,
    FuturesDashboardResponse,
    FuturesDashboardSection,
    FuturesFilterParams,
    FuturesLeaderboardResponse,
    FuturesLeaderboardRow,
)

logger = logging.getLogger(__name__)


def _exchange_label(exchange: str | None) -> str | None:
    if not exchange:
        return None
    return EXCHANGE_LABELS.get(exchange, exchange)


def _product_label(product: str | None) -> str | None:
    if not product:
        return None
    return PRODUCT_LABELS.get(product, product)


# Exchange quote units only. Contract multipliers and turnover units are separate.
_QUOTE_UNITS = {
    **{
        ("SHFE", f"{root}0"): "元/吨"
        for root in (
            "CU",
            "AL",
            "AO",
            "ZN",
            "PB",
            "NI",
            "SN",
            "RB",
            "WR",
            "HC",
            "SS",
            "RU",
            "BU",
            "FU",
            "SP",
        )
    },
    ("SHFE", "AU0"): "元/克",
    ("SHFE", "AG0"): "元/千克",
    ("INE", "SC0"): "元/桶",
    ("INE", "EC0"): "指数点",
    ("INE", "BC0"): "元/吨",
    ("INE", "LU0"): "元/吨",
    ("INE", "NR0"): "元/吨",
    ("GFEX", "LC0"): "元/吨",
    ("DCE", "I0"): "元/吨",
    ("DCE", "M0"): "元/吨",
}


_DISPLAY_NAMES = {
    ("SHFE", "AL0"): "沪铝",
    ("SHFE", "CU0"): "沪铜",
    ("SHFE", "AO0"): "氧化铝",
    ("SHFE", "AU0"): "沪金",
    ("SHFE", "AG0"): "沪银",
    ("SHFE", "RB0"): "螺纹钢",
    ("INE", "SC0"): "原油",
    ("GFEX", "LC0"): "碳酸锂",
    ("DCE", "I0"): "铁矿石",
    ("DCE", "M0"): "豆粕",
}


def _display_name(contract: FuturesContract) -> str:
    name = _DISPLAY_NAMES.get((contract.exchange, contract.code))
    if name and contract.name in (contract.code, f"{contract.code[:-1]}主力"):
        return f"{name}主力"
    return contract.name


def delivery_month(code: str, symbol: str | None) -> str | None:
    """Exact ordinary contract only. CZCE also uses three-digit month codes."""
    if not isinstance(symbol, str) or not code.endswith("0"):
        return None
    symbol = symbol.strip().upper()
    match = re.fullmatch(r"([A-Z]+)[0-9]{1,2}(?:0[1-9]|1[0-2])", symbol)
    return symbol if match and match[1] == code[:-1] else None


def _product(contract: FuturesContract) -> str:
    # Legacy catalogues predate the alumina mapping. Respect exchange identity.
    if contract.exchange == "SHFE" and contract.code == "AO0":
        return "金属"
    return contract.product


def _contract_to_out(
    contract: FuturesContract, latest: FuturesDailyBar | None
) -> FuturesContractOut:
    stored = contract.underlying_instrument
    month = delivery_month(contract.code, stored)
    warning = None
    if latest and latest.source and latest.source.startswith("akshare:oi:"):
        # Latest accepted bar is more precise than an undated directory entry.
        month = _bar_month(latest)
    elif contract.exchange == "DCE":
        # Earlier discovery guessed a nearby month even if all probes failed.
        month = None
        warning = "大商所沿用新浪主连，目录候选月未经逐日核实。"
    elif stored and not month:
        warning = "目录含 TAS 或非标准合约，已隔离，实际月份待核。"
    return FuturesContractOut(
        code=contract.code,
        name=_display_name(contract),
        exchange=contract.exchange,
        exchange_label=_exchange_label(contract.exchange),
        product=_product(contract),
        underlying_instrument=month,
        latest_trade_date=latest.trade_date if latest else None,
        mapping_warning=warning,
        contract_size=contract.contract_size,
        price_unit=contract.price_unit or _QUOTE_UNITS.get((contract.exchange, contract.code)),
        quote_unit=contract.quote_unit,
        is_main=bool(contract.is_main),
        list_date=contract.list_date,
        delist_date=contract.delist_date,
        last_seen_at=contract.last_seen_at,
    )


def _bar_month(bar: FuturesDailyBar) -> str | None:
    if not bar.source or not bar.source.startswith("akshare:oi:"):
        return None
    return delivery_month(bar.code, bar.source.removeprefix("akshare:oi:"))


def _bar_to_out(
    bar: FuturesDailyBar,
    name: str | None = None,
    previous_month: str | None = None,
    exchange: str | None = None,
) -> FuturesDailyBarOut:
    month = _bar_month(bar)
    rolled = month != previous_month if month and previous_month else None
    # Explicit Sina continuous bars have no same-month previous settlement.
    unverified = bar.source == "akshare:sina"
    pre_settle = None if rolled or unverified else bar.pre_settle
    settle_change = None
    # Preserve non-positive legacy observations for audit, not as tradeable quotes.
    settle = bar.settle if bar.settle and bar.settle > 0 else None
    if pre_settle is not None and pre_settle <= 0:
        pre_settle = None
    if settle is not None and pre_settle is not None:
        settle_change = float((settle - pre_settle) / pre_settle * 100)
    # AKShare emits zero for absent turnover on some venues even with trades.
    turnover = bar.turnover
    if turnover == 0 and bar.volume and (bar.source or "").startswith("akshare"):
        turnover = None

    return FuturesDailyBarOut(
        code=bar.code,
        source=bar.source,
        underlying_instrument=month,
        rollover=rolled,
        name=name,
        trade_date=bar.trade_date,
        open=bar.open,
        high=bar.high,
        low=bar.low,
        close=bar.close,
        settle=settle,
        pre_settle=pre_settle,
        volume=bar.volume,
        open_interest=bar.open_interest,
        turnover=turnover,
        # SHFE and INE daily reports quote turnover in ten thousand yuan.
        # https://www.shfe.com.cn/reports/tradedata/dailyandweeklydata/
        turnover_unit=(
            "万元"
            if (
                turnover is not None
                and exchange in {"SHFE", "INE"}
                and (bar.source == "akshare" or month)
            )
            else None
        ),
        warehouse_receipts=bar.warehouse_receipts,
        settle_change_pct=settle_change,
        change_pct=None,  # No previous close is stored.
    )


class FuturesService:
    """Read-only helpers for futures contracts and daily bars."""

    def __init__(self, db: Session) -> None:
        self.db = db

    # ------------------------------------------------------------------
    # Contracts
    # ------------------------------------------------------------------

    def list_contracts(self, params: FuturesFilterParams) -> tuple[list[FuturesContractOut], int]:
        """Paginated list of futures contracts."""
        stmt = select(FuturesContract)
        count_stmt = select(func.count(FuturesContract.id))

        conditions: list[Any] = []
        if params.exchange:
            conditions.append(FuturesContract.exchange == params.exchange.upper())
        if params.product:
            effective_product = case(
                (and_(FuturesContract.code == "AO0", FuturesContract.exchange == "SHFE"), "金属"),
                else_=FuturesContract.product,
            )
            conditions.append(effective_product == params.product)
        if params.is_main is not None:
            conditions.append(FuturesContract.is_main == params.is_main)
        if params.search:
            like = f"%{params.search}%"
            conditions.append(
                or_(
                    FuturesContract.code.ilike(like),
                    FuturesContract.name.ilike(like),
                    *(
                        and_(FuturesContract.exchange == exchange, FuturesContract.code == code)
                        for (exchange, code), name in _DISPLAY_NAMES.items()
                        if params.search in f"{name}主力"
                    ),
                )
            )

        if conditions:
            stmt = stmt.where(and_(*conditions))
            count_stmt = count_stmt.where(and_(*conditions))

        total = self.db.execute(count_stmt).scalar() or 0

        offset = (params.page - 1) * params.page_size
        stmt = (
            stmt.order_by(FuturesContract.exchange, FuturesContract.product, FuturesContract.code)
            .offset(offset)
            .limit(params.page_size)
        )
        rows = self.db.execute(stmt).scalars().all()
        latest = self.get_latest_bars_for_codes([r.code for r in rows])
        return [_contract_to_out(r, latest.get(r.code)) for r in rows], int(total)

    def get_contract(self, code: str) -> FuturesContract | None:
        return self.db.query(FuturesContract).filter(FuturesContract.code == code).first()

    def upsert_contracts(self, records: list[dict[str, Any]]) -> int:
        """Insert or update contract rows from a list of dicts.

        Each dict should have at least: code, name, exchange, product,
        and optionally underlying_instrument, is_main.
        """
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        if not records:
            return 0

        # Build a copy without the SQLAlchemy ORM fields
        cleaned: list[dict[str, Any]] = []
        for r in records:
            cleaned.append(
                {
                    "code": r["code"],
                    "name": r["name"],
                    "exchange": r["exchange"],
                    "product": r["product"],
                    "is_main": r.get("is_main", True),
                    "underlying_instrument": delivery_month(
                        r["code"], r.get("underlying_instrument")
                    ),
                    "contract_size": r.get("contract_size"),
                    "price_unit": r.get("price_unit"),
                    "quote_unit": r.get("quote_unit"),
                    "list_date": r.get("list_date"),
                    "delist_date": r.get("delist_date"),
                    "source": r.get("source", "akshare"),
                    "last_seen_at": datetime.now(UTC),
                }
            )

        stmt = pg_insert(FuturesContract).values(cleaned)
        update_cols = {
            "name": stmt.excluded.name,
            "exchange": stmt.excluded.exchange,
            "product": stmt.excluded.product,
            "is_main": stmt.excluded.is_main,
            "underlying_instrument": stmt.excluded.underlying_instrument,
            "contract_size": func.coalesce(
                stmt.excluded.contract_size, FuturesContract.contract_size
            ),
            "price_unit": func.coalesce(stmt.excluded.price_unit, FuturesContract.price_unit),
            "quote_unit": func.coalesce(stmt.excluded.quote_unit, FuturesContract.quote_unit),
            "list_date": func.coalesce(stmt.excluded.list_date, FuturesContract.list_date),
            "delist_date": func.coalesce(stmt.excluded.delist_date, FuturesContract.delist_date),
            "source": stmt.excluded.source,
            "last_seen_at": stmt.excluded.last_seen_at,
        }
        stmt = stmt.on_conflict_do_update(index_elements=["code"], set_=update_cols)
        self.db.execute(stmt)
        self.db.commit()
        return len(cleaned)

    # ------------------------------------------------------------------
    # Daily bars
    # ------------------------------------------------------------------

    def get_daily_bars(
        self,
        code: str | None,
        start: date | None = None,
        end: date | None = None,
        limit: int = 365,
        before: date | None = None,
    ) -> list[FuturesDailyBar]:
        stmt = select(FuturesDailyBar)
        conditions: list[Any] = []
        if code:
            conditions.append(FuturesDailyBar.code == code)
        if start:
            conditions.append(FuturesDailyBar.trade_date >= start)
        if end:
            conditions.append(FuturesDailyBar.trade_date <= end)
        if before:
            conditions.append(FuturesDailyBar.trade_date < before)
        if conditions:
            stmt = stmt.where(and_(*conditions))
        stmt = stmt.order_by(desc(FuturesDailyBar.trade_date), FuturesDailyBar.code).limit(limit)
        return list(self.db.execute(stmt).scalars().all())

    def daily_history(
        self,
        code: str | None,
        start: date | None,
        end: date | None,
        limit: int,
        before: date | None,
    ) -> FuturesDailyBarListResponse:
        # One look-behind row preserves the rollover flag across page boundaries.
        rows = self.get_daily_bars(code, start, end, limit + 1, before)
        has_more = len(rows) > limit
        previous = _bar_month(rows[-1]) if has_more and code else None
        items = []
        exchanges = (
            dict(
                self.db.execute(
                    select(FuturesContract.code, FuturesContract.exchange).where(
                        FuturesContract.code.in_({r.code for r in rows})
                    )
                ).all()
            )
            if rows
            else {}
        )
        for row in reversed(rows[:limit]):
            item = _bar_to_out(row, previous_month=previous, exchange=exchanges.get(row.code))
            items.append(item)
            if code:
                previous = item.underlying_instrument

        warnings = []
        if any(not item.underlying_instrument for item in items):
            warnings.append("部分交易日未保存实际月合约，无法逐日识别换月。")
        if exchanges.get(code) == "DCE" and warnings:
            warnings.append("新浪主连无同月昨结，旧记录的昨结可能来自前一笔主连，换月时不可比。")
        if code == "SC0" and warnings:
            warnings.append("原油旧目录曾混入 TAS，缺少月合约的历史记录尚未逐日复核。")
        nonpositive = sum(r.settle is not None and r.settle <= 0 for r in rows[:limit])
        if nonpositive:
            warnings.append(f"本次读取有 {nonpositive} 条非正结算价待核，图表和结算涨跌已排除。")
        if items and items[0].trade_date < date(2020, 1, 1):
            warnings.append("2020 年前后部分商品量仓由双边改为单边，源值未统一换算。")
        return FuturesDailyBarListResponse(
            code=code, items=items, count=len(items), has_more=has_more, warnings=warnings
        )

    def get_latest_bar(self, code: str) -> FuturesDailyBar | None:
        return (
            self.db.query(FuturesDailyBar)
            .filter(FuturesDailyBar.code == code)
            .order_by(desc(FuturesDailyBar.trade_date))
            .first()
        )

    def get_latest_bars_for_codes(self, codes: list[str]) -> dict[str, FuturesDailyBar]:
        """Latest bar per code in a single pass.

        Returns a dict keyed by code. Codes with no data are omitted.
        """
        if not codes:
            return {}

        # Sub-select to get per-code max trade_date
        subq = (
            select(
                FuturesDailyBar.code,
                func.max(FuturesDailyBar.trade_date).label("max_date"),
            )
            .where(FuturesDailyBar.code.in_(codes))
            .group_by(FuturesDailyBar.code)
            .subquery()
        )

        stmt = select(FuturesDailyBar).join(
            subq,
            and_(
                FuturesDailyBar.code == subq.c.code,
                FuturesDailyBar.trade_date == subq.c.max_date,
            ),
        )
        rows = self.db.execute(stmt.execution_options(populate_existing=True)).scalars().all()
        return {row.code: row for row in rows}

    def upsert_daily_bars(self, records: list[dict[str, Any]]) -> int:
        """Upsert daily bars keyed on (code, trade_date)."""
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        if not records:
            return 0

        cleaned: list[dict[str, Any]] = []
        for r in records:
            cleaned.append(
                {
                    "code": r["code"],
                    "trade_date": r["trade_date"],
                    "open": r.get("open"),
                    "high": r.get("high"),
                    "low": r.get("low"),
                    "close": r.get("close"),
                    "settle": r.get("settle"),
                    "pre_settle": r.get("pre_settle"),
                    "volume": r.get("volume"),
                    "open_interest": r.get("open_interest"),
                    "turnover": r.get("turnover"),
                    "warehouse_receipts": r.get("warehouse_receipts"),
                    "source": r.get("source", "akshare"),
                }
            )

        stmt = pg_insert(FuturesDailyBar).values(cleaned)
        update_cols = {
            "open": stmt.excluded.open,
            "high": stmt.excluded.high,
            "low": stmt.excluded.low,
            "close": stmt.excluded.close,
            "settle": stmt.excluded.settle,
            "pre_settle": stmt.excluded.pre_settle,
            "volume": stmt.excluded.volume,
            "open_interest": stmt.excluded.open_interest,
            "turnover": stmt.excluded.turnover,
            "warehouse_receipts": stmt.excluded.warehouse_receipts,
            "source": stmt.excluded.source,
        }
        stmt = stmt.on_conflict_do_update(index_elements=["code", "trade_date"], set_=update_cols)
        # Keep the directory and accepted bars in a single transaction.
        # Read the latest persisted leader, not the last candidate in the
        # incoming batch (possibly a backfill, TAS or a rejected price).
        codes = sorted({row["code"] for row in cleaned})
        try:
            contracts = self.db.scalars(
                select(FuturesContract)
                .where(FuturesContract.code.in_(codes))
                .order_by(FuturesContract.code)
                .with_for_update()
            ).all()
            self.db.execute(stmt)
            latest = self.get_latest_bars_for_codes(codes)
            for contract in contracts:
                bar = latest.get(contract.code)
                if bar and (month := _bar_month(bar)):
                    contract.underlying_instrument = month
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        return len(cleaned)

    # ------------------------------------------------------------------
    # Dashboard / leaderboard
    # ------------------------------------------------------------------

    def build_dashboard(self) -> FuturesDashboardResponse:
        """Group latest-day bars by product category for the home page."""
        contracts = (
            self.db.query(FuturesContract)
            .filter(FuturesContract.is_main == True)  # noqa: E712
            .all()
        )
        codes = [c.code for c in contracts]
        if not codes:
            return FuturesDashboardResponse(sections=[], trade_date=None, total_contracts=0)

        contract_by_code = {c.code: c for c in contracts}
        latest_by_code = self.get_latest_bars_for_codes(codes)
        if not latest_by_code:
            return FuturesDashboardResponse(
                sections=[], trade_date=None, total_contracts=len(codes)
            )

        # Determine most-recent trade date across all latest bars
        trade_date = max(b.trade_date for b in latest_by_code.values())

        # Filter to bars on the most-recent trade date
        today_bars = {
            code: bar for code, bar in latest_by_code.items() if bar.trade_date == trade_date
        }
        if not today_bars:
            # Fall back to whatever was the latest available
            today_bars = latest_by_code

        sections: list[FuturesDashboardSection] = []
        from app.models.futures import PROD_AGRI, PROD_ENERGY, PROD_FINANCIAL, PROD_METAL

        groups = [PROD_METAL, PROD_ENERGY, PROD_AGRI, PROD_FINANCIAL]
        groups.extend(sorted({_product(c) for c in contracts}.difference(groups)))
        for product_key in groups:
            items: list[FuturesDailyBarOut] = []
            for code, bar in today_bars.items():
                contract = contract_by_code.get(code)
                if not contract or _product(contract) != product_key:
                    continue
                items.append(
                    _bar_to_out(bar, name=_display_name(contract), exchange=contract.exchange)
                )

            if not items:
                continue

            # Sort by settle_change_pct desc to find best/worst
            ranked = sorted(
                items,
                key=lambda x: (x.settle_change_pct is None, -(x.settle_change_pct or 0.0)),
            )
            best = next(
                (it for it in ranked if it.settle_change_pct is not None),
                None,
            )
            worst = next(
                (it for it in reversed(ranked) if it.settle_change_pct is not None),
                None,
            )
            sections.append(
                FuturesDashboardSection(
                    product=product_key,
                    product_label=_product_label(product_key),
                    items=items,
                    best_performer=best,
                    worst_performer=worst,
                    count=len(items),
                )
            )

        return FuturesDashboardResponse(
            sections=sections, trade_date=trade_date, total_contracts=len(contracts)
        )

    def build_leaderboard(
        self, exchange: str | None = None, direction: str = "gainers", top_n: int = 30
    ) -> FuturesLeaderboardResponse:
        """Sorted leaderboard by settle_change_pct for the latest trade date."""
        contracts_q = self.db.query(FuturesContract).filter(
            FuturesContract.is_main == True  # noqa: E712
        )
        if exchange:
            contracts_q = contracts_q.filter(FuturesContract.exchange == exchange.upper())
        contracts = contracts_q.all()
        if not contracts:
            return FuturesLeaderboardResponse(items=[], direction=direction, exchange=exchange)

        codes = [c.code for c in contracts]
        latest_by_code = self.get_latest_bars_for_codes(codes)
        if not latest_by_code:
            return FuturesLeaderboardResponse(items=[], direction=direction, exchange=exchange)

        trade_date = max(b.trade_date for b in latest_by_code.values())
        contract_by_code = {c.code: c for c in contracts}

        rows: list[FuturesLeaderboardRow] = []
        for code, bar in latest_by_code.items():
            contract = contract_by_code.get(code)
            if not contract or bar.trade_date != trade_date:
                continue
            item = _bar_to_out(bar, exchange=contract.exchange)
            rows.append(
                FuturesLeaderboardRow(
                    code=code,
                    name=_display_name(contract),
                    exchange=contract.exchange,
                    product=_product(contract),
                    close=bar.close,
                    settle=item.settle,
                    pre_settle=item.pre_settle,
                    change_pct=item.settle_change_pct,
                    volume=bar.volume,
                    open_interest=bar.open_interest,
                    turnover=item.turnover,
                )
            )

        ranked = [r for r in rows if r.change_pct is not None]
        ranked.sort(key=lambda r: r.change_pct, reverse=(direction == "gainers"))
        top = ranked[:top_n]

        return FuturesLeaderboardResponse(
            items=top,
            direction=direction,
            exchange=(exchange.upper() if exchange else None),
            trade_date=trade_date,
        )

    # ------------------------------------------------------------------
    # Stats
    # ------------------------------------------------------------------

    def stats(self) -> dict[str, Any]:
        """High-level counts for diagnostics / ETL ops."""
        total_contracts = (
            self.db.query(func.count(FuturesContract.id))
            .filter(FuturesContract.is_main == True)  # noqa: E712
            .scalar()
            or 0
        )
        total_bars = self.db.query(func.count(FuturesDailyBar.id)).scalar() or 0
        latest_date = self.db.query(func.max(FuturesDailyBar.trade_date)).scalar()
        return {
            "total_contracts": int(total_contracts),
            "total_bars": int(total_bars),
            "latest_trade_date": latest_date.isoformat() if latest_date else None,
        }
