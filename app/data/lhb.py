"""Classify the disclosure window, independent of its publication date."""

from decimal import Decimal
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from app.models.microstructure import LhbRecord

DisclosureWindow = Literal["daily", "multi", "unknown"]
AmountCheck = Literal["matched", "mismatch", "incomplete"]


def disclosure_window(reason: str | None) -> DisclosureWindow:
    text = (reason or "").strip()
    if any(term in text for term in ("累计", "连续", "交易日内", "多日")):
        return "multi"
    if any(term in text for term in (
        "日涨", "日跌", "日换手", "日振幅", "日价格", "日收盘", "当日", "单日",
    )):
        return "daily"
    return "unknown"


def check_amounts(r: "LhbRecord") -> tuple[float | None, AmountCheck]:
    """Check the percentage denominator separately from the buy/sell breakdown."""
    # Eastmoney DEAL_NET_RATIO is a percentage, despite the legacy column name.
    # Only label it when the stored turnover and net independently support it.
    net, buy, sell = r.lhb_net_amount, r.lhb_buy_amount, r.lhb_sell_amount
    pct = None
    if (
        r.source == "akshare"
        and net is not None
        and r.amount is not None
        and r.amount > 0
        and r.net_buy_amt is not None
        and (r.net_buy_amt == 0 or net * r.net_buy_amt > 0)
        and abs(r.net_buy_amt - net * 100 / r.amount) <= Decimal("0.00005")
    ):
        pct = float(r.net_buy_amt)
    check: AmountCheck = "incomplete"
    if net is not None and buy is not None and sell is not None:
        check = "matched" if abs(net - (buy - sell)) <= Decimal("0.01") else "mismatch"
    return (None if check == 'mismatch' else pct), check


AmountEvidence = Literal[
    "no_disclosure", "no_daily_amount", "conflicting_daily", "same_amount", "different_amount"
]


def compare_daily(value: Decimal, amounts: set[Decimal] | None) -> AmountEvidence:
    """Compare reported values only. None means no same-code disclosure on that date."""
    if amounts is None:
        return "no_disclosure"
    if not amounts:
        return "no_daily_amount"
    if len(amounts) > 1:
        return "conflicting_daily"
    return "same_amount" if value in amounts else "different_amount"
