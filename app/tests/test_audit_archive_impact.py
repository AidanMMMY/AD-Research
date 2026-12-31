"""No historical strategy or signal is rerun here."""

from datetime import timedelta
from decimal import Decimal

import pytest

from scripts import audit_archive_impact as sample


def test_projection_uses_observations_and_a_common_basis():
    target = sample.TARGETS[0]
    day = target + timedelta(days=1)
    bars = {target - timedelta(days=n): (Decimal(20), Decimal(1)) for n in range(1, 256)}
    bars[day] = (Decimal(10), Decimal(2))
    previous = sample.project(bars)
    inserted = sample.project(bars | {target: (Decimal(12), Decimal(2))})
    assert previous[day]["ma5"] == Decimal("10")
    assert inserted[day]["ma5"] == Decimal("10.4")
    assert previous[day]["return_1y"] == inserted[day]["return_1y"] == 0
    changed, stats = sample.compare(
        previous, inserted, {day: {"ma5": Decimal("10"), "ma10": Decimal("10.2")}}
    )
    assert changed == {day}
    assert stats["ma5"] == {"matches_before": 1}
    assert stats["ma10"] == {"matches_after": 1}
    assert stats["ma60"] == {"missing": 1}


def test_snapshot_change_blocks_even_readonly_projection(monkeypatch):
    monkeypatch.setattr(sample, "audit", lambda *_: {"sha256": "different"})
    with pytest.raises(ValueError, match="changed_admission"):
        sample.impact(None)
