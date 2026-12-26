from datetime import date, timedelta

import pytest

from app.models.etf import ETFInfo, InstrumentDailyBar, StockFundamental
from app.schemas.etf import ETFFilterParams
from app.services.etf_service import ETFService
from app.services.favorite_service import FavoriteService


@pytest.fixture
def library(db_session, monkeypatch):
    cached = {}
    monkeypatch.setattr("app.services.etf_service.cache_get", cached.get)
    monkeypatch.setattr(
        "app.services.etf_service.cache_set", lambda k, v, ttl: cached.update({k: v})
    )
    day = date(2026, 12, 24)
    db_session.add_all(
        [
            ETFInfo(
                code="AAPL.US", name="Apple", name_zh="苹果", market="US", instrument_type="STOCK"
            ),
            ETFInfo(code="B", name="B", market="A股", instrument_type="STOCK"),
            ETFInfo(code="C", name="C", market="A股", instrument_type="ETF", fund_size=9000),
        ]
    )
    db_session.flush()
    db_session.add(StockFundamental(stock_code="B", trade_date=day, total_mv=3))
    for code, price, pct in (("AAPL.US", 110, None), ("B", 120, 3)):
        # Supply at least 30 actual US sessions as well as weekends and full closures.
        for shift in range(-49, 2):
            db_session.add(
                InstrumentDailyBar(
                    etf_code=code,
                    trade_date=day + timedelta(days=shift),
                    close=100 if shift < 0 else price,
                    is_synthetic=shift > 0,
                    change_pct=pct,
                )
            )
    db_session.flush()
    return ETFService(db_session)


def test_library_search_canonical_type_and_literal_percent(library):
    result = library.list_etfs(ETFFilterParams(instrument_type="stock", search=" 苹果 "))
    assert result.total == 1 and result.items[0].code == "AAPL.US"
    assert result.items[0].trend is None
    assert not library.list_etfs(ETFFilterParams(search="%")).items


def test_library_rank_full_set_and_show_real_bars(library):
    def page(sort, number):
        params = ETFFilterParams(with_quotes=True, sort=sort, page_size=1, page=number)
        return library.list_etfs(params).items[0]

    for sort, order in [
        ("-close", ["B", "AAPL.US", "C"]),
        ("-change", ["AAPL.US", "B", "C"]),
        ("date", ["AAPL.US", "B", "C"]),
        ("-size", ["B", "C", "AAPL.US"]),
    ]:
        assert [page(sort, i).code for i in [1, 2, 3]] == order
    item = page("-change", 1)
    assert item.quote_date == date(2026, 12, 24) and item.change_from == date(2026, 12, 23)
    assert item.change_pct == pytest.approx(10)
    assert len(item.trend) == 30 and item.trend[-1] == 110
    assert page("-change", 2).change_pct == 3
    assert page("-change", 3).close is None
    assert page("-size", 1).market_cap == 30000
    result = library.list_etfs(ETFFilterParams(with_quotes=True, min_fund_size=10000))
    assert [x.code for x in result.items] == ["B"]


def test_selected_scoped_to_current_user_and_requested_page(library):
    service = FavoriteService(library.db)
    service.add_favorite("a", "B")
    service.add_favorite("b", "C")
    assert service.selected_codes("a", ["B", "C"]) == ["B"]
    assert service.selected_codes("a", ["C"]) == []
    assert service.selected_codes("b", ["B", "C"]) == ["C"]
