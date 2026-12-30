"""Paper (simulated) trading service.

Manages paper-trade accounts, order placement with immediate execution
at market price, position tracking, and P&L calculation.

Orders use *market-order semantics*: they fill immediately at the current
Binance price.  Limit orders are supported but also fill at market if the
limit price is better than or equal to the market price.
"""

from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import partial
from time import monotonic
from typing import TYPE_CHECKING

from sqlalchemy import exists
from sqlalchemy.orm import Session

from app.core.paper_trade_lease import PaperBudgetExpired
from app.data.providers.akshare_provider import AkshareProvider
from app.data.providers.binance_provider import BinanceProvider
from app.data.providers.yfinance_provider import YFinanceProvider
from app.models.etf import ETFInfo
from app.models.etl import Signal
from app.models.trading import PaperTradeAccount, PaperTradeOrder, PaperTradePosition
from app.models.user import User
from app.services.backtest_market import instrument_profile
from app.services.signal_quality import invalid_crypto_signal_ids, visible_signal_scope

if TYPE_CHECKING:
    from app.core.paper_progress import PaperRunProgress
    from app.core.paper_trade_lease import PaperTradeLease
    from app.data.providers.base import DataProvider


class PaperTradingError(Exception):
    """Raised when a paper-trade operation cannot be completed."""


_ORDER_TICK = Decimal("0.00000001")
_ORDER_BOUND = Decimal("10000000000")


def _fits_order_column(value: Decimal) -> bool:
    """Do not silently discard sub-tick quantities or limits in NUMERIC(18,8)."""
    return (
        value.is_finite()
        and _ORDER_TICK <= value < _ORDER_BOUND
        and value.quantize(_ORDER_TICK) == value
    )


def _quote_prices(frame, codes: list[str]) -> dict[str, Decimal]:
    """Use one positive, representable quote per requested code, independent of row order."""
    if (
        frame.empty
        or not frame.columns.is_unique
        or not {"etf_code", "price"} <= set(frame.columns)
    ):
        return {}
    requested = set(codes)
    seen: set[str] = set()
    prices: dict[str, Decimal] = {}
    for code, raw in frame[["etf_code", "price"]].itertuples(index=False, name=None):
        if not isinstance(code, str) or code not in requested:
            continue
        if code in seen:
            prices.pop(code, None)
            continue
        seen.add(code)
        try:
            value = Decimal(str(raw))
            if not value.is_finite() or not _ORDER_TICK <= value < _ORDER_BOUND:
                continue
            value = value.quantize(_ORDER_TICK, rounding=ROUND_HALF_UP)
        except (InvalidOperation, ValueError):
            continue
        if value < _ORDER_BOUND:
            prices[code] = value
    return prices


# ---------------------------------------------------------------------------
# Auto-trade sizing (quant P0-8)
#
# Position sizing is now scaled by signal strength rather than a fixed
# allocation.  ``BASE_POSITION_PCT`` is the allocation used when the
# signal strength is at the maximum (100).  A weaker signal (e.g. 40/100)
# is allocated ``BASE * 40/100`` of equity, capped at
# ``MAX_POSITION_PCT``.
# ---------------------------------------------------------------------------
BASE_POSITION_PCT = Decimal("0.10")  # 10% baseline for a max-strength signal
MAX_POSITION_PCT = Decimal("0.25")  # hard cap regardless of strength
MIN_POSITION_PCT = Decimal("0.01")  # below this we skip the trade (rounding)


def _sizing_fraction(strength: int | None) -> Decimal:
    magnitude = abs(int(strength if strength is not None else 50))
    return min(BASE_POSITION_PCT * (Decimal(magnitude) / Decimal("100")), MAX_POSITION_PCT)


def _incompatible_auto_route(code: str, info: ETFInfo | None) -> bool:
    """Exclude known mismatches without turning on new automatic markets.

    The mainland adapter only returns fund_etf_spot_em. The current .US
    route strips the suffix and requests a US listing, even for BTC.US.
    Unrecognised dotted suffixes would otherwise reach the crypto client.
    """
    if info is None:
        return True
    market, kind, _ = instrument_profile(code, info)
    if code.endswith((".SH", ".SZ")):
        return market != "cn_a" or kind != "ETF"
    if code.endswith(".US"):
        return market != "us"
    return "." in code


def _same_ledger(currency, code, info):
    if info is None or _incompatible_auto_route(code, info):
        return False
    market, kind, quote_currency = instrument_profile(code, info)
    if quote_currency != currency:
        return False
    if currency == "CNY":
        return market == "cn_a" and kind == "ETF" and code.endswith((".SH", ".SZ"))
    if currency == "USD":
        return market == "us" and kind in {"ETF", "STOCK"} and code.endswith(".US")
    return currency == "USDT" and market == "crypto" and code.endswith("USDT") and "." not in code


def _market_provider(providers: dict[str, "DataProvider"], instrument_code: str) -> "DataProvider":
    """Select the appropriate provider based on instrument code suffix.

    Returns the provider instance for the given market. Raises
    PaperTradingError if no provider is available for the market.
    """
    # Determine market from code suffix
    if instrument_code.endswith(".SH") or instrument_code.endswith(".SZ"):
        market = "cn"
    elif instrument_code.endswith(".HK"):
        market = "hk"
    elif instrument_code.endswith(".US"):
        market = "us"
    else:
        # No suffix: assume crypto (BTC, ETH, etc.)
        market = "crypto"

    # Return cached provider if available
    if market in providers:
        return providers[market]

    # Create provider based on market
    if market == "cn":
        provider = AkshareProvider()
        # Health check warns but doesn't block - actual fetch errors are more informative
        if not provider.check_health():
            import logging

            logging.warning("AkshareProvider health check failed, but allowing use")
        providers[market] = provider
        return provider

    elif market == "hk":
        # 港股暂不支持，返回明确错误
        raise PaperTradingError("该市场暂无可用行情源: 港股")

    elif market == "us":
        provider = YFinanceProvider()
        if not provider.check_health():
            import logging

            logging.warning("YFinanceProvider health check failed, but allowing use")
        providers[market] = provider
        return provider

    elif market == "crypto":
        provider = BinanceProvider()
        # Health check warns but doesn't block - network issues may be transient
        if not provider.check_health():
            import logging

            logging.warning("BinanceProvider health check failed, but allowing use")
        providers[market] = provider
        return provider

    # Fallback (should not reach here)
    raise PaperTradingError(f"未知市场: {instrument_code}")


def _scheduled_prices(providers: dict[str, "DataProvider"], codes: list[str]) -> dict[str, Decimal]:
    provider = _market_provider(providers, codes[0])
    return _quote_prices(provider.fetch_realtime_quotes(codes), codes)


class PaperTradingService:
    """Simulated trading with market-aware provider selection.

    Provider mapping by instrument code suffix:
      - .SH / .SZ → A股 → AkshareProvider
      - .HK      → 港股 → (暂时不支持，返回错误)
      - .US      → 美股 → YFinanceProvider
      - 无后缀 / BTC / ETH → 加密 → BinanceProvider

    Usage::

        service = PaperTradingService(db)
        account = service.create_account("My Account", Decimal("10000"), user_id=1)
        order = service.place_order(account.id, "BTC.US", "BUY", Decimal("0.01"))
        pnl = service.get_pnl_summary(account.id)
    """

    def __init__(self, db: Session):
        self.db = db
        self.progress: PaperRunProgress | None = None
        self.quote_lease: PaperTradeLease | None = None
        self._providers: dict[str, DataProvider] = {}

    def _read_quotes(self, codes: list[str], stage: str) -> dict[str, Decimal]:
        observer = self.progress
        start = observer.start_quote() if observer else 0.0
        prices = None
        try:
            if self.quote_lease is not None:
                # The adapter thread only sees its own cache and public symbols.
                prices = self.quote_lease.read_quote(
                    partial(_scheduled_prices, self._providers, list(codes))
                )
            else:
                provider = self._get_provider(codes[0])
                prices = _quote_prices(provider.fetch_realtime_quotes(codes), codes)
            return prices
        finally:
            if observer:
                observer.quote(
                    stage, codes[0], len(codes), None if prices is None else len(prices), start
                )

    def _get_provider_for_code(self, instrument_code: str) -> "DataProvider":
        return _market_provider(self._providers, instrument_code)

    def _get_provider(self, instrument_code: str) -> "DataProvider":
        """Get provider for a single instrument. Convenience method."""
        return self._get_provider_for_code(instrument_code)

    # ------------------------------------------------------------------
    # Account CRUD
    # ------------------------------------------------------------------

    def create_account(
        self,
        name: str,
        initial_balance: Decimal = Decimal("10000"),
        *,
        user_id: int,
        currency: str = "USD",
    ) -> PaperTradeAccount:
        """Create a new paper-trade account.

        ``user_id`` is required: the model column is NOT NULL
        (multi-tenant ownership).
        """
        account = PaperTradeAccount(
            user_id=user_id,
            name=name,
            initial_balance=initial_balance,
            cash=initial_balance,
            currency=currency,
        )
        self.db.add(account)
        self.db.commit()
        self.db.refresh(account)
        return account

    def get_account(self, account_id: int, user_id: int | None = None) -> PaperTradeAccount | None:
        """Return a single account or None."""
        query = self.db.query(PaperTradeAccount).filter(
            PaperTradeAccount.id == account_id,
            PaperTradeAccount.status == "active",
        )
        if user_id is not None:
            query = query.filter(PaperTradeAccount.user_id == user_id)
        return query.first()

    def get_accounts(self, user_id: int | None = None) -> list[PaperTradeAccount]:
        """Return all active accounts."""
        query = self.db.query(PaperTradeAccount).filter(PaperTradeAccount.status == "active")
        if user_id is not None:
            query = query.filter(PaperTradeAccount.user_id == user_id)
        return query.order_by(PaperTradeAccount.created_at.desc()).all()

    def set_schedule(self, account_id: int, user_id: int, enabled: bool):
        account = (
            self.db.query(PaperTradeAccount)
            .filter_by(id=account_id, user_id=user_id, status="active")
            .with_for_update()
            .populate_existing()
            .one_or_none()
        )
        if not account:
            return None
        account.scheduled_since = (
            (account.scheduled_since or datetime.now(UTC)) if enabled else None
        )
        self.db.commit()
        return account

    def scheduled_accounts(self):
        a = PaperTradeAccount
        return (
            self.db.query(a)
            .join(User, User.id == a.user_id)
            .filter(
                a.status == "active",
                a.scheduled_since.is_not(None),
                User.is_active.is_(True),
                User.must_change_password.is_(False),
            )
        )

    def archive_account(self, account_id: int, user_id: int | None = None) -> bool:
        """Soft-delete by setting status='archived'."""
        account = self.get_account(account_id, user_id)
        if not account:
            return False
        account.scheduled_since = None
        account.status = "archived"
        self.db.commit()
        return True

    # ------------------------------------------------------------------
    # Order placement
    # ------------------------------------------------------------------

    @staticmethod
    def _already_applied(account_id: int, signal_id):
        return exists().where(
            PaperTradeOrder.account_id == account_id,
            PaperTradeOrder.signal_id == signal_id,
            PaperTradeOrder.status.in_(("filled", "pending")),
        )

    def _check_signal(
        self, account: PaperTradeAccount, signal_id: int, code: str, side: str, *, locked: bool
    ) -> None:
        query = (
            self.db.query(Signal, ETFInfo)
            .join(ETFInfo, Signal.etf_code == ETFInfo.code)
            .filter(
                Signal.id == signal_id,
                Signal.etf_code == code,
                Signal.signal_type == side,
                visible_signal_scope(account.user_id),
            )
        )
        if locked:
            query = query.with_for_update(read=True, of=Signal).populate_existing()
        linked = query.first()
        if linked is None or invalid_crypto_signal_ids(self.db, [linked]):
            raise PaperTradingError("Signal unavailable for this order")
        if self.db.query(self._already_applied(account.id, signal_id)).scalar():
            raise PaperTradingError("该账户已处理此信号，或有待处理的关联委托")

    def place_order(
        self,
        account_id: int,
        instrument_code: str,
        order_type: str,  # BUY | SELL
        quantity: Decimal,
        price: Decimal | None = None,
        signal_id: int | None = None,
        *,
        _scheduler_lease: "PaperTradeLease | None" = None,
    ) -> PaperTradeOrder:
        """Place and immediately execute a simulated order.

        Returns the filled order.  Raises ``PaperTradingError`` when the
        order cannot be placed (insufficient funds, unknown instrument, etc.).

        If *price* is omitted the order fills at the current Binance last
        price (market order).  If a limit price is supplied the order only
        fills when the market price is at-or-better than the limit.
        """
        if not _fits_order_column(quantity) or (
            price is not None and not _fits_order_column(price)
        ):
            raise PaperTradingError("数量与限价须大于零，整数最多 10 位，小数最多 8 位")

        # 1. Validate account
        account = self.get_account(account_id)
        if not account:
            raise PaperTradingError(f"Account {account_id} not found or archived")

        owner_id = account.user_id
        if signal_id is not None:
            self._check_signal(account, signal_id, instrument_code, order_type, locked=False)

        # 2. Validate instrument
        instrument = self.db.query(ETFInfo).filter(ETFInfo.code == instrument_code).first()
        if not instrument:
            raise PaperTradingError(f"Instrument {instrument_code} not found")

        if not _same_ledger(account.currency, instrument_code, instrument):
            raise PaperTradingError("标的与账户币种或行情通道不匹配，不执行跨币种模拟")
        if _scheduler_lease is not None:
            self.db.rollback()  # Dedicated scheduler session, preflight reads only.
            _scheduler_lease.check_budget()

        # 3. Get current market price (use market-specific provider)
        try:
            market_price = self._read_quotes([instrument_code], "execution").get(instrument_code)
            if market_price is None:
                raise PaperTradingError("未取得该标的唯一有效的报价，本次模拟委托未成交")
        except (PaperTradingError, PaperBudgetExpired):
            raise
        except Exception as exc:
            raise PaperTradingError("暂时无法获取行情，本次模拟委托未成交") from exc

        if _scheduler_lease is not None:
            _scheduler_lease.checkpoint(before_fill=True)

        # 4. Check limit price
        if price is not None:
            if order_type == "BUY" and market_price > price:
                raise PaperTradingError(
                    f"Market price {market_price} > limit {price} — order would not fill"
                )
            if order_type == "SELL" and market_price < price:
                raise PaperTradingError(
                    f"Market price {market_price} < limit {price} — order would not fill"
                )
            execution_price = price if order_type == "BUY" else price
        else:
            execution_price = market_price

        # 5. Validate funds
        notional = execution_price * quantity
        # Cash and position market value use NUMERIC(18,4), unlike order quantities.
        if not Decimal("0.0001") <= notional < Decimal("1e14"):
            raise PaperTradingError("模拟成交金额须在 0.0001 至 100 万亿之间（不含上限）")
        # Never hold the account lock while waiting for the quote. Re-read
        # balances after any concurrent commit, then check this signal in a
        # separate statement under the same lock (PostgreSQL READ COMMITTED).
        # A rejected fill rolls back its savepoint and releases the row lock.
        with self.db.begin_nested():
            current = (
                self.db.query(PaperTradeAccount)
                .filter_by(id=account_id, user_id=owner_id, status="active")
                .with_for_update()
                .populate_existing()
                .first()
            )
            if current is None:
                raise PaperTradingError("模拟账户已不可用")
            if (
                _scheduler_lease is not None
                and not self.scheduled_accounts().filter(PaperTradeAccount.id == account_id).first()
            ):
                raise PaperTradingError("定时模拟已关闭或账户不可用")
            if signal_id is not None:
                self._check_signal(current, signal_id, instrument_code, order_type, locked=True)
            order = self._fill_order(
                current, instrument, order_type, quantity, execution_price, signal_id, notional
            )
        self.db.commit()
        self.db.refresh(order)
        return order

    def _fill_order(
        self,
        account: PaperTradeAccount,
        instrument: ETFInfo,
        order_type: str,
        quantity: Decimal,
        execution_price: Decimal,
        signal_id: int | None,
        notional: Decimal,
    ) -> PaperTradeOrder:
        """Apply one simulated fill while holding the account row lock."""
        account_id = account.id
        instrument_code = instrument.code
        if order_type == "BUY":
            if account.cash < notional:
                raise PaperTradingError(f"Insufficient cash: need {notional}, have {account.cash}")
        else:
            # SELL — check position
            position = self._get_or_create_position(account_id, instrument_code)
            if position.quantity < quantity:
                raise PaperTradingError(
                    f"Insufficient position: need {quantity}, have {position.quantity}"
                )

        # 6. Create the order record
        order = PaperTradeOrder(
            account_id=account_id,
            instrument_code=instrument_code,
            order_type=order_type,
            price=execution_price,
            quantity=quantity,
            filled_quantity=quantity,  # immediate fill
            status="filled",
            signal_id=signal_id,
            filled_at=datetime.now(UTC),
        )
        order.instrument_name = instrument.name
        self.db.add(order)

        # 7. Update account cash
        if order_type == "BUY":
            account.cash -= notional
        else:
            account.cash += notional

        # 8. Update position (VWAP for BUY, reduce for SELL)
        position = self._get_or_create_position(account_id, instrument_code)
        if order_type == "BUY":
            if position.quantity == 0:
                position.avg_cost = execution_price
                position.quantity = quantity
            else:
                old_qty = position.quantity
                total_cost = old_qty * position.avg_cost + quantity * execution_price
                position.quantity = old_qty + quantity
                position.avg_cost = total_cost / position.quantity
        else:
            # SELL — reduce position, realise PnL
            realized = quantity * (execution_price - position.avg_cost)
            position.realized_pnl = (position.realized_pnl or 0) + realized
            position.quantity -= quantity
            if position.quantity <= 0:
                position.avg_cost = Decimal("0")
                position.quantity = Decimal("0")
                position.market_value = Decimal("0")
                position.unrealized_pnl = Decimal("0")

        # Mark to market (only for non-zero positions)
        if position.quantity > 0:
            position.market_value = position.quantity * execution_price
            position.unrealized_pnl = position.quantity * (execution_price - position.avg_cost)
        self.db.add(position)

        return order

    def cancel_order(self, order_id: int, *, account_id: int) -> bool:
        """Apply ownership scope and the pending-state transition atomically."""
        changed = (
            self.db.query(PaperTradeOrder)
            .filter(
                PaperTradeOrder.id == order_id,
                PaperTradeOrder.account_id == account_id,
                PaperTradeOrder.status == "pending",
            )
            .update({PaperTradeOrder.status: "cancelled"}, synchronize_session="fetch")
        )
        if changed:
            self.db.commit()
        return bool(changed)

    # ------------------------------------------------------------------
    # Positions
    # ------------------------------------------------------------------

    def _position_prices(
        self, codes: list[str], *, lease: "PaperTradeLease | None" = None
    ) -> dict[str, Decimal]:
        quotes: dict[str, Decimal] = {}
        market_codes: dict[str, list[str]] = {}
        for code in codes:
            if code.endswith((".SH", ".SZ")):
                market = "cn"
            elif code.endswith(".HK"):
                market = "hk"
            elif code.endswith(".US"):
                market = "us"
            else:
                market = "crypto"
            market_codes.setdefault(market, []).append(code)
        for group in market_codes.values():
            if lease is not None:
                lease.check_budget()
            try:
                quotes.update(self._read_quotes(group, "valuation"))
            except PaperBudgetExpired:
                raise
            except Exception:
                # Keep the stored valuation when this provider is unavailable.
                continue
        return quotes

    def get_positions(self, account_id: int) -> list[PaperTradePosition]:
        """Return positions with quantity > 0, enriched with instrument name."""
        positions = (
            self.db.query(PaperTradePosition)
            .filter(
                PaperTradePosition.account_id == account_id,
                PaperTradePosition.quantity > 0,
            )
            .all()
        )

        # Enrich with instrument names
        codes = [p.instrument_code for p in positions]
        instruments = {}
        if codes:
            rows = self.db.query(ETFInfo.code, ETFInfo.name).filter(ETFInfo.code.in_(codes)).all()
            instruments = {r.code: r.name for r in rows}

        quotes = self._position_prices(codes)
        for pos in positions:
            pos.instrument_name = instruments.get(pos.instrument_code)
            current_price = quotes.get(pos.instrument_code)
            pos.current_price = current_price
            pos.pnl_pct = None
            if current_price is not None:
                pos.market_value = pos.quantity * current_price
                if pos.quantity > 0:
                    pos.unrealized_pnl = pos.quantity * (current_price - pos.avg_cost)
                if pos.avg_cost > 0 and pos.quantity > 0:
                    pos.pnl_pct = ((current_price - pos.avg_cost) / pos.avg_cost) * 100

        return positions

    def get_orders(self, account_id: int, limit: int = 50) -> list[PaperTradeOrder]:
        """Return recent orders for an account, newest first."""
        orders = (
            self.db.query(PaperTradeOrder)
            .filter(PaperTradeOrder.account_id == account_id)
            .order_by(PaperTradeOrder.created_at.desc())
            .limit(limit)
            .all()
        )

        # Enrich with instrument names
        codes = [o.instrument_code for o in orders]
        instruments = {}
        if codes:
            rows = self.db.query(ETFInfo.code, ETFInfo.name).filter(ETFInfo.code.in_(codes)).all()
            instruments = {r.code: r.name for r in rows}

        for order in orders:
            order.instrument_name = instruments.get(order.instrument_code)

        return orders

    # ------------------------------------------------------------------
    # PnL
    # ------------------------------------------------------------------

    def get_pnl_summary(self, account_id: int) -> dict:
        """Return a P&L summary dict for the account."""
        account = self.get_account(account_id)
        if not account:
            raise PaperTradingError(f"Account {account_id} not found")

        # Aggregate positions in a single query.  We previously delegated
        # to ``update_market_values`` here, which issued its own
        # ``SELECT * FROM paper_trade_position`` plus a commit — a
        # textbook N+1 pattern (extra DB round-trip per call).  Instead,
        # we now fetch positions once and refresh market values inline
        # with a single batched Binance quote request.
        positions = (
            self.db.query(PaperTradePosition)
            .filter(PaperTradePosition.account_id == account_id)
            .all()
        )

        # Refresh market values inline: batched quote fetch per market, in-memory
        # update, single commit.  Failures are swallowed so a transient
        # provider outage doesn't break the summary endpoint.
        quotes: dict[str, Decimal] = {}
        try:
            open_codes = list({p.instrument_code for p in positions if p.quantity > 0})
            if open_codes:
                # Group codes by market
                market_codes: dict[str, list[str]] = {}
                for code in open_codes:
                    if code.endswith(".SH") or code.endswith(".SZ"):
                        market = "cn"
                    elif code.endswith(".HK"):
                        market = "hk"
                    elif code.endswith(".US"):
                        market = "us"
                    else:
                        market = "crypto"
                    market_codes.setdefault(market, []).append(code)

                # Fetch quotes from each market's provider
                for market, market_code_list in market_codes.items():
                    try:
                        provider = self._get_provider(market_code_list[0])
                        quotes_df = provider.fetch_realtime_quotes(market_code_list)
                        quotes.update(_quote_prices(quotes_df, market_code_list))
                    except PaperTradingError:
                        continue
                    except Exception:
                        continue

                for pos in positions:
                    if pos.quantity <= 0:
                        continue
                    price = quotes.get(pos.instrument_code)
                    if price is None or price <= 0:
                        continue
                    pos.market_value = pos.quantity * price
                    pos.unrealized_pnl = pos.quantity * (price - pos.avg_cost)
                self.db.commit()
        except Exception:
            pass

        total_market_value = Decimal("0")
        total_unrealized = Decimal("0")
        total_realized = Decimal("0")
        for pos in positions:
            total_market_value += pos.market_value or 0
            total_unrealized += pos.unrealized_pnl or 0
            total_realized += pos.realized_pnl or 0

        total_pnl = total_unrealized + total_realized
        total_equity = account.cash + total_market_value
        pnl_pct = None
        if account.initial_balance > 0:
            pnl_pct = (total_pnl / account.initial_balance) * 100

        # Trade statistics
        orders = (
            self.db.query(PaperTradeOrder)
            .filter(
                PaperTradeOrder.account_id == account_id,
                PaperTradeOrder.status == "filled",
            )
            .order_by(PaperTradeOrder.created_at.asc())
            .all()
        )

        trade_count = len(orders)
        win_count = 0
        if trade_count > 0:
            # Per-SELL realised PnL via FIFO cost-basis matching against
            # prior BUY orders on the same instrument.  This correctly
            # attributes wins/losses to each closing trade, including
            # multiple round-trips on the same instrument.
            buy_lots: dict[str, list[dict]] = {}
            realised_pnls: list[Decimal] = []
            for o in orders:
                if o.order_type == "BUY":
                    buy_lots.setdefault(o.instrument_code, []).append(
                        {
                            "qty": Decimal(o.filled_quantity or 0),
                            "price": Decimal(o.price or 0),
                        }
                    )
                elif o.order_type == "SELL":
                    remaining = Decimal(o.filled_quantity or 0)
                    sell_price = Decimal(o.price or 0)
                    lots = buy_lots.get(o.instrument_code, [])
                    pnl = Decimal("0")
                    while remaining > 0 and lots:
                        lot = lots[0]
                        take = min(remaining, lot["qty"])
                        pnl += take * (sell_price - lot["price"])
                        lot["qty"] -= take
                        remaining -= take
                        if lot["qty"] <= 0:
                            lots.pop(0)
                    # If we sold more than held, treat unmatched quantity
                    # as a flat break-even so the win-rate count is not
                    # distorted by short positions.
                    realised_pnls.append(pnl)
            win_count = sum(1 for p in realised_pnls if p > 0)
            denom = max(1, len(realised_pnls))
            win_rate = Decimal(str(win_count)) / Decimal(str(denom))
        else:
            win_rate = None

        return {
            "account_id": account_id,
            "total_equity": total_equity,
            "cash": account.cash,
            "market_value": total_market_value,
            "unrealized_pnl": total_unrealized,
            "realized_pnl": total_realized,
            "total_pnl": total_pnl,
            "pnl_pct": pnl_pct,
            "trade_count": trade_count,
            "win_count": win_count,
            "win_rate": win_rate,
        }

    # ------------------------------------------------------------------
    # Market-value sync
    # ------------------------------------------------------------------

    def update_market_values(self, account_id: int | None = None) -> int:
        """Fetch latest prices from market-specific providers and update position market values.

        If *account_id* is None, all active accounts are updated.
        Returns the number of positions updated.
        """
        query = self.db.query(PaperTradePosition).filter(PaperTradePosition.quantity > 0)
        if account_id is not None:
            query = query.filter(PaperTradePosition.account_id == account_id)

        positions = query.all()
        if not positions:
            return 0

        codes = list({p.instrument_code for p in positions})

        # Group codes by market
        market_codes: dict[str, list[str]] = {}
        for code in codes:
            if code.endswith(".SH") or code.endswith(".SZ"):
                market = "cn"
            elif code.endswith(".HK"):
                market = "hk"
            elif code.endswith(".US"):
                market = "us"
            else:
                market = "crypto"
            market_codes.setdefault(market, []).append(code)

        quotes: dict[str, Decimal] = {}
        try:
            # Fetch quotes from each market's provider
            for market, market_code_list in market_codes.items():
                try:
                    provider = self._get_provider(market_code_list[0])
                    quotes_df = provider.fetch_realtime_quotes(market_code_list)
                    quotes.update(_quote_prices(quotes_df, market_code_list))
                except PaperTradingError:
                    continue
                except Exception:
                    continue
        except Exception:
            return 0

        updated = 0
        for pos in positions:
            price = quotes.get(pos.instrument_code)
            if price is None or price <= 0:
                continue
            pos.market_value = pos.quantity * price
            if pos.quantity > 0:
                pos.unrealized_pnl = pos.quantity * (price - pos.avg_cost)
            updated += 1

        self.db.commit()
        return updated

    # ------------------------------------------------------------------
    # Auto-trade from signals
    # ------------------------------------------------------------------

    def _auto_equity(
        self, account_id: int, owner_id: int, lease: "PaperTradeLease | None"
    ) -> Decimal:
        # Take a single consistent snapshot. Sizing must never dirty unrelated
        # positions or flush stale valuations before acquiring the account lock.
        pos = PaperTradePosition
        acct = PaperTradeAccount
        rows = (
            self.db.query(acct.cash, pos.instrument_code, pos.quantity, pos.market_value)
            .outerjoin(pos, (pos.account_id == acct.id) & (pos.quantity > 0))
            .filter(acct.id == account_id, acct.user_id == owner_id, acct.status == "active")
            .all()
        )
        if lease is not None:
            self.db.rollback()
        if not rows:
            raise PaperTradingError("模拟账户已不可用")
        prices = self._position_prices(
            [r.instrument_code for r in rows if r.instrument_code], lease=lease
        )
        equity = rows[0].cash
        for row in rows:
            price = prices.get(row.instrument_code)
            equity += row.quantity * price if price is not None else row.market_value or 0
        return equity

    def auto_trade_from_signals(
        self,
        account_id: int,
        trade_date: date | None = None,
        *,
        scheduler_lease: "PaperTradeLease | None" = None,
    ) -> list[PaperTradeOrder]:
        """Execute shared and owner-specific BUY/SELL signals on the given date.

        Signals are looked up from the ``signal`` table.  Each BUY allocates
        a strength-weighted fraction of equity. Each SELL closes the full
        position. Only the scheduler owns a fresh per-account session and
        can end its read transactions before waiting for external quotes.
        """
        if scheduler_lease is not None and self.db.in_transaction():
            raise RuntimeError("Quote read release requires a fresh scheduler session")
        if trade_date is None:
            trade_date = date.today()

        account = self.get_account(account_id)
        if not account:
            return []

        if (
            scheduler_lease is not None
            and not self.scheduled_accounts().filter(PaperTradeAccount.id == account_id).first()
        ):
            return []
        signals = (
            self.db.query(Signal, ETFInfo)
            .outerjoin(ETFInfo, Signal.etf_code == ETFInfo.code)
            .filter(
                Signal.trade_date == trade_date,
                ~self._already_applied(account_id, Signal.id),
                Signal.signal_type.in_(("BUY", "SELL")),
                visible_signal_scope(account.user_id),
            )
            .order_by(Signal.created_at.asc(), Signal.id.asc())
            .all()
        )

        orders: list[PaperTradeOrder] = []

        invalid = invalid_crypto_signal_ids(self.db, signals)
        if scheduler_lease is not None and signals:
            from app.services.signal_quality import mismatched_signal_ids, scheduled_closes

            closes = scheduled_closes(trade_date, datetime.now(UTC))
            mismatches = mismatched_signal_ids(signals, closes)
            invalid.update(mismatches)
            if self.progress:
                self.progress.counts["mismatched_close"] += len(mismatches)
        owner_id = account.user_id
        # Do not dereference expired ORM instances on each iteration after
        # a rollback or a successful fill commits the previous transaction.
        candidates = [
            (sig.id, sig.etf_code, sig.signal_type, sig.strength)
            for sig, info in signals
            if sig.id not in invalid and _same_ledger(account.currency, sig.etf_code, info)
        ]
        progress = self.progress
        if progress:
            progress.counts["selected"] += len(signals)
            progress.counts["excluded"] += len(signals) - len(candidates)
        del signals
        # fund_etf_spot_em always loads the full market. Share only the sizing
        # snapshot within this account, never valuation or execution prices.
        cn_codes = {
            code
            for _, code, side, strength in candidates
            if scheduler_lease is not None
            and side == "BUY"
            and code.endswith((".SH", ".SZ"))
            and _sizing_fraction(strength) >= MIN_POSITION_PCT
        }
        cn_prices: dict[str, Decimal] = {}
        cn_until = None
        for signal_id, code, side, raw_strength in candidates:
            if scheduler_lease is not None:
                scheduler_lease.checkpoint()
            if progress:
                progress.tick()
                progress.counts["visited"] += 1
            try:
                if side == "BUY":
                    sizing_pct = _sizing_fraction(raw_strength)
                    if sizing_pct < MIN_POSITION_PCT:
                        if progress:
                            progress.counts["size_below_minimum"] += 1
                        # Below 1% — rounding/fees would dominate. Skip.
                        continue

                    if scheduler_lease is not None:
                        self.db.rollback()
                    if code in cn_codes:
                        if cn_until is None or monotonic() >= cn_until:
                            try:
                                cn_prices = self._read_quotes(sorted(cn_codes), "sizing")
                            except PaperBudgetExpired:
                                raise
                            except Exception:
                                cn_prices = {}
                            cn_until = monotonic() + 15
                        elif progress:
                            progress.counts["sizing_snapshot_reuse"] += 1
                        market_price = cn_prices.get(code)
                    else:
                        market_price = self._get_current_price(code)
                    if scheduler_lease is not None:
                        scheduler_lease.check_budget()
                    if market_price is None or market_price <= 0:
                        if progress:
                            progress.counts["missing_price"] += 1
                        continue
                    equity = self._auto_equity(account_id, owner_id, scheduler_lease)
                    quantity = equity * sizing_pct / market_price
                    # Round to reasonable precision (8 decimals for crypto)
                    quantity = quantity.quantize(Decimal("0.00000001"))
                    if quantity <= 0:
                        if progress:
                            progress.counts["zero_quantity"] += 1
                        continue
                    order = self.place_order(
                        account_id,
                        code,
                        "BUY",
                        quantity,
                        signal_id=signal_id,
                        _scheduler_lease=scheduler_lease,
                    )

                elif side == "SELL":
                    position = (
                        self.db.query(PaperTradePosition)
                        .filter(
                            PaperTradePosition.account_id == account_id,
                            PaperTradePosition.instrument_code == code,
                            PaperTradePosition.quantity > 0,
                        )
                        .first()
                    )
                    if position is None:
                        if progress:
                            progress.counts["no_position"] += 1
                        continue
                    order = self.place_order(
                        account_id,
                        code,
                        "SELL",
                        position.quantity,
                        signal_id=signal_id,
                        _scheduler_lease=scheduler_lease,
                    )
                else:
                    continue
                orders.append(order)
                if progress:
                    progress.counts["filled"] += 1
            except PaperTradingError:
                if progress:
                    progress.counts["declined"] += 1
                # Skip signals that can't be executed (e.g. insufficient funds)
                continue

        return orders

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _get_or_create_position(self, account_id: int, instrument_code: str) -> PaperTradePosition:
        """Return existing position or create a new zero-position row."""
        position = (
            self.db.query(PaperTradePosition)
            .filter(
                PaperTradePosition.account_id == account_id,
                PaperTradePosition.instrument_code == instrument_code,
            )
            .populate_existing()
            .first()
        )
        if position is None:
            position = PaperTradePosition(
                account_id=account_id,
                instrument_code=instrument_code,
                quantity=0,
                avg_cost=0,
            )
            self.db.add(position)
            self.db.flush()  # assign an id without committing
        return position

    def _get_current_price(self, instrument_code: str) -> Decimal | None:
        """Fetch the latest price for a single instrument using market-specific provider."""
        try:
            return self._read_quotes([instrument_code], "sizing").get(instrument_code)
        except PaperBudgetExpired:
            raise
        except Exception:
            return None
