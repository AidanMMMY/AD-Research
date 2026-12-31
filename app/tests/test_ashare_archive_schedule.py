"""No real scheduler, Redis, disk, provider or DB needed."""

import sys
from contextlib import nullcontext
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from app.scheduler_jobs import ashare_archive as job


def test_register_exhaustive_shanghai_day():
    scheduler = Mock()
    job.register(scheduler)
    scheduler.add_job.assert_called_once()
    args, options = scheduler.add_job.call_args
    assert args == (job.run_once,)
    assert options["id"] == "ashare_archive"
    assert options["replace_existing"] and options["coalesce"] and options["max_instances"] == 1
    trigger = options["trigger"]
    local = ZoneInfo("Asia/Shanghai")
    assert str(trigger.timezone) == str(local)
    start = datetime(2026, 12, 31, tzinfo=local)
    tick = trigger.get_next_fire_time(None, start)
    times = []
    while tick.date() == start.date():
        times.append((tick.hour, tick.minute))
        tick = trigger.get_next_fire_time(tick, tick)
    assert times == [
        (h, m) for h in range(24) if h <= 5 or 11 <= h <= 14 or h >= 18 for m in range(3, 54, 5)
    ]


@pytest.fixture
def gates(monkeypatch):
    clock = Mock()
    clock.now.return_value = datetime(2026, 12, 31, 15, 3)
    lock = Mock(return_value=nullcontext(True))
    busy = set()
    redis = SimpleNamespace(exists=lambda *keys: len(busy.intersection(keys)))
    disk = Mock(return_value=SimpleNamespace(free=14 * 1024**3))
    worker = Mock(return_value={"status": "idle"})
    monkeypatch.setattr(job, "datetime", clock)
    monkeypatch.setattr(job, "redis_lock", lock)
    monkeypatch.setattr(job, "get_redis_client", lambda: redis)
    monkeypatch.setattr(job, "disk_usage", disk)
    monkeypatch.setitem(
        sys.modules, "app.services.ashare_archive", SimpleNamespace(run_next=worker)
    )
    return SimpleNamespace(clock=clock, lock=lock, busy=busy, disk=disk, worker=worker)


def test_outside_window_and_manual(gates):
    assert job.run_once()["status"] == "outside_window"
    gates.lock.assert_not_called()
    assert job.run_once(operator=True) == {"status": "idle"}
    gates.lock.assert_called_once_with("ashare_archive", expire_seconds=600)
    gates.disk.assert_called_once_with("/")
    gates.worker.assert_called_once_with()


def test_one_scheduled_slice(gates):
    gates.clock.now.return_value = datetime(2027, 1, 1, 0, 3)
    gates.worker.return_value = {"status": "complete", "inserted": 17}
    assert job.run_once() == gates.worker.return_value
    gates.clock.now.assert_called_once_with(ZoneInfo("Asia/Shanghai"))
    gates.worker.assert_called_once_with()


@pytest.mark.parametrize(
    "key",
    [
        "lock:daily_pipeline",
        "lock:a_stock_daily_pipeline",
        "lock:a_stock_fundamental",
        "lock:a_stock_fundamental_pipeline",
        "lock:daily_digest",
        "lock:indicator_pipeline",
        "ad_research:indicator:a_share:2026-12-31:fh=False",
        "ad_research:indicator:a_share:2026-12-23:fh=True",
    ],
)
def test_primary_work_takes_priority_even_for_operator(gates, key):
    gates.busy.add(key)
    assert job.run_once(operator=True)["status"] == "primary_busy"
    gates.worker.assert_not_called()


def test_pause_disk_and_concurrent_runner_apply_to_operator(gates):
    gates.busy.add("ashare_archive:pause")
    assert job.run_once(operator=True)["status"] == "paused"
    gates.busy.clear()
    gates.disk.return_value.free -= 1
    assert job.run_once(operator=True)["status"] == "low_disk"
    gates.lock.return_value = nullcontext(False)
    assert job.run_once(operator=True)["status"] == "locked"
    gates.worker.assert_not_called()


@pytest.mark.parametrize("failure", ["lock", "disk", "worker"])
def test_fail_closed_without_exposing_exception(gates, failure, caplog):
    getattr(gates, failure).side_effect = RuntimeError("private_payload")
    result = job.run_once(operator=True)
    assert result == {"status": "error", "phase": "worker" if failure == "worker" else "gate"}
    assert "private_payload" not in caplog.text
    assert gates.worker.call_count == int(failure == "worker")


def test_completed_indicator_marker_does_not_hold_archive(gates):
    reservation = "ad_research:indicator:a_share:2026-12-31:fh=False"
    gates.busy.add(reservation)
    assert job.run_once(operator=True)["status"] == "primary_busy"
    gates.busy.remove(reservation)
    gates.busy.add("ad:indicator:done:A股:2026-12-31")
    assert job.run_once(operator=True)["status"] == "idle"
    gates.worker.assert_called_once_with()
