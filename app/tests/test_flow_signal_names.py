from datetime import date

from app.models.etf import ETFInfo
from app.models.fund_flow import EtfFundFlow, FlowSignal
from app.schemas.fund_flow import FlowSignalListResponse
from app.services.fund_flow_service import list_etf, list_signals


def test_signal_page_matches_full_code_and_keeps_unmatched(db_session):
    db_session.add_all([
        ETFInfo(code="000001.SZ", name="平安银行", name_zh=" "),
        ETFInfo(code="000002.SZ", name="Example", name_zh="中文简称"),
        ETFInfo(code="000003.SZ", name="000003.SZ"),
    ])
    for code in ("000001.SH", "000001.SZ", "000002.SZ", "000003.SZ"):
        db_session.add(FlowSignal(ts_code=code, trade_date=date(2026, 12, 24), composite_score=10))
    db_session.flush()
    first = FlowSignalListResponse.model_validate(list_signals(db_session, page_size=2))
    second = FlowSignalListResponse.model_validate(list_signals(db_session, page_size=2, page=2))
    assert first.total == second.total == 4
    assert [r.name for r in first.items + second.items] == [None, "平安银行", "中文简称", None]


def test_premium_ranking_keeps_nulls_last_and_breaks_ties(db_session):
    for code, rate in (("513100.SH", None), ("513300.SH", 0), ("513200.SH", 0)):
        db_session.add(EtfFundFlow(ts_code=code, trade_date=date(2026, 12, 24), premium_rate=rate))
    db_session.flush()
    for sort in ("premium_rate", "-premium_rate"):
        result = list_etf(db_session, sort=sort)
        assert [r["ts_code"] for r in result["items"]] == ["513200.SH", "513300.SH", "513100.SH"]
