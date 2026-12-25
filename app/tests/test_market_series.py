from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import event

from app.api.v1.macro import recent_series
from app.models.macro import MacroIndicator
from app.schemas.macro import MacroIndicatorSeries
from app.services.macro_service import MacroDataService


def test_recent_series_has_one_source_per_code(db_session):
    start = date(2026, 1, 1)
    for code, source, n in [("a", "fred", 40), ("a", "yfinance", 40), ("b", "fred", 4)]:
        for i in range(n):
            db_session.add(
                MacroIndicator(
                    code=code,
                    region="us",
                    name_zh=code,
                    unit="%",
                    period=start + timedelta(days=i),
                    source=source,
                    value=i if source == "yfinance" else 0,
                )
            )
    db_session.flush()
    queries = []

    def capture(*_args):
        queries.append(1)

    connection = db_session.connection()
    event.listen(connection, "before_cursor_execute", capture)
    try:
        data = recent_series("a,a,b,c", MacroDataService(db_session))
    finally:
        event.remove(connection, "before_cursor_execute", capture)
    assert len(queries) == 1
    assert set(data) == {"a", "b"}
    a = MacroIndicatorSeries(**data["a"])
    assert a.source == "yfinance"
    assert [p.value for p in a.points] == list(range(10, 40))
    assert [p["value"] for p in data["b"]["points"]] == [0] * 4


@pytest.mark.parametrize("codes", [",a", "a" * 81, ",".join(map(str, range(41)))])
def test_recent_series_bounded(codes):
    with pytest.raises(HTTPException) as exc:
        recent_series(codes)
    assert exc.value.status_code == 422
