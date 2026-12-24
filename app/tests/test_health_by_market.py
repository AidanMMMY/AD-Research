from datetime import datetime, timedelta
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

from app.core import health


def test_one_fresh_market_cannot_mask_another(monkeypatch):
    engine = MagicMock()
    monkeypatch.setattr(health, "_health_engine", engine)
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    engine.connect.return_value.__enter__.return_value.execute.return_value.all.return_value = [
        ("A股", today - timedelta(days=12)), ("US", today), ("HK", None),
        ("JP", today + timedelta(days=1)),
    ]
    result = health._check_data_staleness()
    assert result["status"] == "warn"
    assert result["stale_markets"] == ["A股", "HK", "JP"]
    assert result["markets"]["US"]["status"] == "ok"


def test_all_providers_cooling_down(monkeypatch):
    monkeypatch.setattr("app.services.llm.check_llm_health",
                        lambda: {"active_chain": ["glm"], "cooling_down": ["glm"]})
    assert health._check_llm_keys()["detail"] == "all_providers_cooling_down"
