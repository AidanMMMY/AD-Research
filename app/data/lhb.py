"""Classify the disclosure window, independent of its publication date."""

from typing import Literal

DisclosureWindow = Literal["daily", "multi", "unknown"]


def disclosure_window(reason: str | None) -> DisclosureWindow:
    text = (reason or "").strip()
    if any(term in text for term in ("累计", "连续", "交易日内", "多日")):
        return "multi"
    if any(term in text for term in (
        "日涨", "日跌", "日换手", "日振幅", "日价格", "日收盘", "当日", "单日",
    )):
        return "daily"
    return "unknown"
