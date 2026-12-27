"""Signal service for persistence and queries."""

from datetime import date
from typing import Any

from sqlalchemy import or_, tuple_
from sqlalchemy.orm import Session

from app.models.etf import ETFInfo
from app.models.etl import Signal, StrategyConfig
from app.services.signal_quality import invalid_crypto_signal_ids, visible_signal_scope
from app.services.strategy_engine import run_strategy_on_instrument, run_strategy_on_universe
from app.strategies.base import StrategyRegistry


def _public_evidence(data: Any) -> dict[str, Any] | None:
    """Published signals contain private strategy inputs mixed with execution metadata."""
    if not isinstance(data, dict):
        return None
    evidence: dict[str, Any] = {}
    if isinstance(data.get("as_of_date"), str):
        try:
            evidence["as_of_date"] = date.fromisoformat(data["as_of_date"]).isoformat()
        except ValueError:
            pass
    if isinstance(data.get("stale"), bool):
        evidence["stale"] = data["stale"]
    return evidence or None


class SignalService:
    """Service for signal operations."""

    def __init__(self, db: Session):
        self.db = db

    def generate_signals(
        self,
        strategy_id: int,
        etf_code: str,
        strategy_type: str,
        params: dict[str, Any],
        trade_date: date,
        user_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Generate and persist signals for a single instrument."""
        signals = run_strategy_on_instrument(
            db=self.db,
            etf_code=etf_code,
            strategy_type=strategy_type,
            params=params,
            trade_date=trade_date,
        )

        persisted = []
        seen_keys = set()
        for sig in signals:
            # Deduplicate within this batch by (strategy, code, date, type)
            key = (strategy_id, etf_code, trade_date, sig.get("type"))
            if key in seen_keys:
                continue
            seen_keys.add(key)

            persisted.extend(
                self._persist_signal(strategy_id, etf_code, trade_date, sig, params, user_id=user_id)
            )

        if persisted:
            self.db.commit()
        return persisted

    def generate_signals_universe(
        self,
        strategy_id: int,
        etf_codes: list[str],
        strategy_type: str,
        params: dict[str, Any],
        trade_date: date,
        user_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Generate and persist signals for a cross-sectional strategy."""
        signals = run_strategy_on_universe(
            db=self.db,
            etf_codes=etf_codes,
            strategy_type=strategy_type,
            params=params,
            trade_date=trade_date,
        )

        persisted = []
        seen_keys = set()
        for sig in signals:
            etf_code = sig.get("etf_code")
            if not etf_code:
                continue

            key = (strategy_id, etf_code, trade_date, sig.get("type"))
            if key in seen_keys:
                continue
            seen_keys.add(key)

            persisted.extend(
                self._persist_signal(strategy_id, etf_code, trade_date, sig, params, user_id=user_id)
            )

        if persisted:
            self.db.commit()
        return persisted

    def _persist_signal(
        self,
        strategy_id: int,
        etf_code: str,
        trade_date: date,
        sig: dict[str, Any],
        params: dict[str, Any],
        user_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Persist a single signal if it does not already exist.

        The signal table has a unique constraint on
        (strategy_id, etf_code, trade_date), so we skip if any signal already
        exists for that key regardless of type.
        """
        existing = (
            self.db.query(Signal)
            .filter(
                Signal.strategy_id == strategy_id,
                Signal.etf_code == etf_code,
                Signal.trade_date == trade_date,
            )
            .first()
        )
        if existing:
            return []

        signal = Signal(
            user_id=user_id,
            strategy_id=strategy_id,
            etf_code=etf_code,
            trade_date=trade_date,
            signal_type=sig["type"],
            strength=sig.get("strength", 50),
            extra_data={**params, **sig.get("metadata", {})},
        )
        self.db.add(signal)
        return [{
            "strategy_id": strategy_id,
            "etf_code": etf_code,
            "trade_date": trade_date.isoformat(),
            "signal_type": sig["type"],
            "strength": sig.get("strength", 50),
        }]

    def get_signals(
        self,
        strategy_id: int | None = None,
        etf_code: str | None = None,
        trade_date: date | None = None,
        limit: int = 100,
        user_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Get signals with optional filtering."""
        # Sort only visible IDs before joining wide JSON, instrument and
        # strategy columns. Keep the whole page in one database snapshot.
        query = self.db.query(Signal.id).filter(visible_signal_scope(user_id))
        if strategy_id:
            query = query.filter(Signal.strategy_id == strategy_id)
        if etf_code:
            query = query.filter(Signal.etf_code == etf_code)
        if trade_date:
            query = query.filter(Signal.trade_date == trade_date)

        # Use a stable cursor when a quarantined row leaves space to fill.
        # Concurrent insertions at the head must not repeat rows on the next page.
        query = query.order_by(Signal.created_at.desc().nulls_last(), Signal.id.desc())
        rows = []
        cursor = None
        while len(rows) < limit:
            size = min(500, max(100 if cursor is not None else 1, limit - len(rows)))
            batch = query
            if cursor is not None:
                if cursor.created_at is None:
                    batch = query.filter(Signal.created_at.is_(None), Signal.id < cursor.id)
                else:
                    batch = query.filter(
                        or_(
                            Signal.created_at.is_(None),
                            tuple_(Signal.created_at, Signal.id) < (cursor.created_at, cursor.id),
                        )
                    )
            ids = batch.limit(size).subquery()
            page = (
                self.db.query(Signal, ETFInfo, StrategyConfig)
                .join(ids, Signal.id == ids.c.id)
                .outerjoin(ETFInfo, Signal.etf_code == ETFInfo.code)
                .outerjoin(StrategyConfig, Signal.strategy_id == StrategyConfig.id)
                .order_by(Signal.created_at.desc().nulls_last(), Signal.id.desc())
                .all()
            )
            invalid = invalid_crypto_signal_ids(self.db, ((sig, info) for sig, info, _ in page))
            rows.extend(row for row in page if row[0].id not in invalid)
            if len(page) < size:
                break
            cursor = page[-1][0]
        items = []
        for sig, etf, strat in rows[:limit]:
            strategy = StrategyRegistry.get(strat.strategy_type) if strat else None
            owns_config = strat is not None and user_id is not None and strat.user_id == user_id
            items.append(
                {
                    "id": sig.id,
                    "strategy_id": sig.strategy_id,
                    "strategy_name": strat.name if owns_config else None,
                    "strategy_type": strat.strategy_type if strat else None,
                    "strategy_family": strategy.family if strategy else None,
                    "etf_code": sig.etf_code,
                    "etf_name": etf.name if etf else None,
                    "name_zh": etf.name_zh if etf else None,
                    "trade_date": sig.trade_date.isoformat() if sig.trade_date else None,
                    "signal_type": sig.signal_type,
                    "strength": sig.strength,
                    "extra_data": (
                        sig.extra_data if owns_config else _public_evidence(sig.extra_data)
                    ),
                    "created_at": sig.created_at.isoformat() if sig.created_at else None,
                }
            )
        return items

    def get_signals_for_etf(
        self,
        etf_code: str,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Get recent trading signals for a single instrument.

        Thin convenience wrapper around :meth:`get_signals` so the crypto
        detail page has a stable, instrument-scoped entry point.
        """
        return self.get_signals(etf_code=etf_code, limit=limit)

    def get_latest_signals(self, limit: int = 50, user_id: int | None = None) -> list[dict[str, Any]]:
        """Get the latest signals, optionally filtered by user."""
        return self.get_signals(limit=limit, user_id=user_id)
