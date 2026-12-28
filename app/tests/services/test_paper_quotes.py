"""Do not turn an ambiguous or unusable quote into a simulated execution."""

from decimal import Decimal
from unittest.mock import Mock

import pandas as pd
import pytest
from pydantic import ValidationError

from app.models.etf import ETFInfo
from app.models.trading import PaperTradeOrder, PaperTradePosition
from app.schemas.trading import PaperOrderCreate
from app.services.paper_trading_service import PaperTradingError, PaperTradingService


@pytest.fixture
def paper(db_session, monkeypatch):
    service = PaperTradingService(db_session)
    db_session.add_all(
        [ETFInfo(code=c, name=c, market="US", currency="USD", instrument_type="STOCK") for c in ("A.US", "B.US")]
    )
    account = service.create_account("isolated", Decimal("1000"), user_id=1)
    provider = Mock()
    monkeypatch.setattr(service, "_get_provider", lambda _: provider)
    return service, provider, account


@pytest.mark.parametrize(
    "rows",
    [
        [("B.US", 5)],
        [("A.US", 10), ("A.US", 20)],
        [("A.US", 10), ("A.US", None)],
        [("A.US", float("nan"))],
        [("A.US", float("inf"))],
        [("A.US", 0)],
        [("A.US", -1)],
        [("A.US", 1e-12)],
        [("A.US", 10**10)],
    ],
)
def test_invalid_quotes_cannot_size_or_fill_orders(paper, rows):
    service, provider, account = paper
    provider.fetch_realtime_quotes.return_value = pd.DataFrame(rows, columns=["etf_code", "price"])
    assert service._get_current_price("A.US") is None
    with pytest.raises(PaperTradingError):
        service.place_order(account.id, "A.US", "BUY", Decimal(1))
    assert account.cash == Decimal(1000)
    assert service.db.query(PaperTradeOrder).count() == 0


def test_exact_match_not_first_row(paper):
    service, provider, account = paper
    provider.fetch_realtime_quotes.return_value = pd.DataFrame(
        [("B.US", 42), ("A.US", 7)], columns=["etf_code", "price"]
    )
    assert service._get_current_price("A.US") == Decimal(7)
    assert service.place_order(account.id, "A.US", "BUY", Decimal(1)).price == Decimal(7)


@pytest.mark.parametrize("entry", ["get_positions", "get_pnl_summary", "update_market_values"])
def test_invalid_position_row_does_not_poison_peer_or_persist(paper, entry):
    service, provider, account = paper
    for code in ("A.US", "B.US"):
        service.db.add(
            PaperTradePosition(
                account_id=account.id,
                instrument_code=code,
                quantity=2,
                avg_cost=20,
                market_value=40,
                unrealized_pnl=0,
            )
        )
    service.db.commit()
    provider.fetch_realtime_quotes.return_value = pd.DataFrame(
        [("A.US", 10), ("A.US", 30), ("B.US", 21)], columns=["etf_code", "price"]
    )
    result = getattr(service, entry)(account.id)
    if entry == "get_positions":
        assert (
            getattr(next(p for p in result if p.instrument_code == "A.US"), "current_price", None)
            is None
        )
    elif entry == "get_pnl_summary":
        assert result["market_value"] == 82
    else:
        assert result == 1
    rows = {p.instrument_code: p.market_value for p in service.db.query(PaperTradePosition)}
    assert rows == {"A.US": 40, "B.US": 42}


@pytest.mark.parametrize("field,value", [("price", 0), ("price", "1e-9"), ("quantity", "1e-9")])
def test_unrepresentable_order_rejected_before_quote(paper, field, value):
    service, provider, account = paper
    values = {"instrument_code": "A.US", "order_type": "SELL", "quantity": Decimal(1)}
    values[field] = Decimal(value)
    with pytest.raises(ValidationError):
        PaperOrderCreate(**values)
    with pytest.raises(PaperTradingError):
        service.place_order(account.id, **values)
    provider.fetch_realtime_quotes.assert_not_called()


def test_order_cannot_round_away_entire_cash_movement(paper):
    service, provider, account = paper
    provider.fetch_realtime_quotes.return_value = pd.DataFrame([{"etf_code": "A.US", "price": 1}])
    with pytest.raises(PaperTradingError):
        service.place_order(account.id, "A.US", "BUY", Decimal("0.00000001"))
    assert service.db.query(PaperTradeOrder).count() == 0
    assert service.db.query(PaperTradePosition).count() == 0
    assert account.cash == 1000


def test_missing_price_clears_previous_quote_only(paper):
    service, provider, account = paper
    provider.fetch_realtime_quotes.return_value = pd.DataFrame([{"etf_code": "A.US", "price": 1}])
    service.place_order(account.id, "A.US", "BUY", Decimal("1"))
    position = service.get_positions(account.id)[0]
    assert position.current_price == 1
    provider.fetch_realtime_quotes.return_value = pd.DataFrame([{"etf_code": "A.US", "price": 0}])
    result = service.get_positions(account.id)[0]
    assert result.current_price is None and result.pnl_pct is None
    assert result.market_value == 1
