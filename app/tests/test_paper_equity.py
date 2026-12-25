from types import SimpleNamespace
from unittest.mock import Mock

from app.api.v1.paper_trading import get_account, list_accounts


def test_unavailable_equity_does_not_fall_back_to_cash_or_starting_balance():
    account = SimpleNamespace(
        id=8,
        name="demo",
        cash=200,
        currency="USDT",
        status="active",
        created_at=None,
        initial_balance=1000,
    )
    user = SimpleNamespace(id=7)
    service = Mock()
    service.get_account.return_value = account
    service.get_accounts.return_value = [account]
    service.get_pnl_summary.side_effect = ValueError("valuation unavailable")
    for row in [get_account(8, user, service), list_accounts(user, service).items[0]]:
        assert row.cash == 200
        assert row.total_value is None
        assert row.pnl_pct is None
    service.get_account.assert_called_once_with(8, user_id=7)
