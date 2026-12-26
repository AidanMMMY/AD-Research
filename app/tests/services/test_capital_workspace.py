from datetime import date, timedelta

from app.api.v1.fund_flow import list_individual_history
from app.models.fund_flow import IndividualFundFlow
from app.services.sector_rotation_service import SectorRotationService


def test_rotation_excludes_source_switches_and_new_industries():
    def rows(names):
        return [{"sector": n, "return_source": "index"} for n in names]

    previous = rows("ABCDE")
    current = rows("EFCBDA")
    current[0]["return_source"] = "equal"
    signals, size = SectorRotationService._consistent_ranks(current, previous)
    assert size == 4
    assert [(s["sector"], s["rank_change"]) for s in signals] == [("A", -3)]


def test_historical_trend_uses_requested_date_and_excludes_future(db_session):
    anchor = date(2024, 3, 11)
    for days in [-15, -7, -6, -1, 0, 1]:
        db_session.add(IndividualFundFlow(
            ts_code="600000.SH", trade_date=anchor + timedelta(days=days),
            main_net_inflow=100, source="test",
        ))
    db_session.flush()
    data = list_individual_history("600000.SH", 7, db_session, as_of=anchor)
    assert [str(r["trade_date"]) for r in data["items"]] == [
        "2024-03-11", "2024-03-10", "2024-03-05"
    ]


def test_sector_history_has_valid_schema_and_respects_type_and_anchor(db_session):
    from app.api.v1.fund_flow import list_sector_history
    from app.models.fund_flow import SectorFundFlow
    from app.schemas.fund_flow import SectorFundFlowListResponse

    anchor = date(2025, 3, 10)
    for days, kind in [(-30, "行业"), (0, "行业"), (0, "概念"), (1, "行业")]:
        db_session.add(SectorFundFlow(
            sector_name="电子", sector_type=kind, trade_date=anchor + timedelta(days=days),
            main_net_inflow=0,
        ))
    db_session.flush()
    rows = list_sector_history("电子", 30, "行业", db_session, as_of=anchor)
    data = SectorFundFlowListResponse.model_validate(rows)
    assert len(data.items) == 1
    assert data.items[0].main_net_inflow == 0 and data.items[0].trade_date == anchor
