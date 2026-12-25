from datetime import date
from decimal import Decimal

import pytest

from app.services.research_verification import Fact, Source, two_places, verify, yoy

JAN = date(2026, 1, 31)
SOURCES = {
    "B": Source(JAN, "https://example.org/forecast", "一"),
    "C": Source(date(2026, 3, 31), "https://example.org/annual", "表二"),
}


def test_provenance_and_nulls():
    facts = {"actual": Fact(None, ("B",), JAN)}
    assert not verify(facts, SOURCES, {"actual": {"v": None, "refs": ["B"]}})
    assert verify(facts, SOURCES, {"actual": {"v": 1, "refs": ["C"]}}) == {
        "actual": ["value", "refs", "future_source"]
    }
    assert verify(facts, SOURCES, {"extra": {}}) == {
        "actual": ["missing_or_malformed"],
        "extra": ["unexpected"],
    }
    with pytest.raises(ValueError):
        verify({"actual": Fact(None, ("C",), JAN)}, SOURCES, {})


@pytest.mark.parametrize("wrong", [True, "1", None, 1.001, float("nan")])
def test_numeric_type_and_duplicate_refs(wrong):
    fact = {"amount": Fact(Decimal("1.00"), ("B",), JAN)}
    assert verify(fact, SOURCES, {"amount": {"v": wrong, "refs": ["B", "B"]}}) == {
        "amount": ["value", "refs"]
    }
    assert verify(fact, SOURCES, {"amount": {"v": 1, "refs": ["B"]}}) == {}


def test_yoy_rounds_only_at_output():
    assert two_places(yoy(Decimal("98.995"), Decimal(100))) == Decimal("-1.01")
    with pytest.raises(ValueError):
        yoy(Decimal("2"), Decimal("-1"))
