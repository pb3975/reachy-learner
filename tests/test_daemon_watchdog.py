"""Reachy daemon health probe and the bounded self-restart of its user unit; fake-backed."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from reachy_learning.config import Settings
from reachy_learning.robot.daemon import DaemonMonitor
from reachy_learning.web.app import create_app


class FakeDaemon:
    def __init__(self, state: str = "running") -> None:
        self.state = state
        self.error: str | None = None
        self.unreachable = False
        self.probes = 0
        self.restarts = 0
        self.fail_restart = False

    def probe(self) -> dict[str, Any]:
        self.probes += 1
        if self.unreachable:
            raise OSError("connection refused")
        return {"type": "daemon_status", "state": self.state, "error": self.error}

    def restart(self) -> str | None:
        self.restarts += 1
        if self.fail_restart:
            return "unit not found"
        self.state, self.error = "running", None
        return None


def test_monitor_reports_states_and_restarts_an_errored_daemon_with_cooldown() -> None:
    now = [0.0]
    daemon = FakeDaemon()
    monitor = DaemonMonitor(daemon.probe, restarter=daemon.restart, clock=lambda: now[0], probe_interval_seconds=10.0, cooldown_seconds=300.0)
    assert monitor.probe() == "running" and daemon.probes == 1
    assert monitor.probe() == "running" and daemon.probes == 1  # cached within the interval
    daemon.state, daemon.error = "error", "Motor communication error! Check connections and power supply."
    assert monitor.probe() == "running"  # still cached
    now[0] = 11.0
    assert monitor.probe() == "error" and monitor.snapshot(probe=False)["error"].startswith("Motor communication")
    daemon.unreachable = True
    assert monitor.probe(force=True) == "unreachable"
    daemon.unreachable = False
    daemon.state = "error"

    busy = [True]
    monitor.busy = lambda: busy[0]
    assert monitor.watchdog_check() is None and daemon.restarts == 0  # never during a move
    busy[0] = False
    recovered: list[int] = []
    monitor.on_restarted = lambda: recovered.append(1)
    assert monitor.watchdog_check() == "restarted" and daemon.restarts == 1 and recovered == [1]
    assert monitor.probe(force=True) == "running"
    daemon.state, daemon.error = "error", "again"
    now[0] = 100.0
    assert monitor.watchdog_check() is None and daemon.restarts == 1  # cooldown
    now[0] = 400.0
    daemon.fail_restart = True
    assert monitor.watchdog_check() == "failed" and daemon.restarts == 2
    snapshot = monitor.snapshot(probe=False)
    assert snapshot["watchdog"]["restarts"] == 2 and snapshot["watchdog"]["last_outcome"].startswith("failed")
    assert snapshot["watchdog"]["checks"] == 4 and snapshot["available"]
    assert DaemonMonitor(None).probe() == "unknown" and DaemonMonitor(None).restart() == "unavailable"
    with pytest.raises(ValueError):
        DaemonMonitor(daemon.probe, cooldown_seconds=1.0)


def test_app_reports_the_daemon_and_runs_the_watchdog_only_when_enabled(tmp_path: Path) -> None:
    daemon = FakeDaemon("error")
    daemon.error = "Motor communication error!"
    off = DaemonMonitor(daemon.probe, restarter=daemon.restart, probe_interval_seconds=1.0)
    app = create_app(Settings(database_path=tmp_path / "off.db", robot_adapter="reachy"), daemon_monitor=off)
    with TestClient(app) as client:
        presence = client.get("/api/device/diagnostics").json()["presence"]
        assert presence["daemon"]["state"] == "error" and presence["daemon"]["watchdog"]["enabled"] is False
    assert daemon.restarts == 0

    on = DaemonMonitor(daemon.probe, restarter=daemon.restart, probe_interval_seconds=1.0)
    app = create_app(Settings(database_path=tmp_path / "on.db", robot_adapter="reachy", daemon_watchdog="on"), daemon_monitor=on)
    with TestClient(app) as client:
        presence = client.get("/api/device/diagnostics").json()["presence"]
        assert presence["daemon"]["watchdog"]["enabled"] is True
        assert on.watchdog_check() == "restarted" and daemon.restarts == 1
        assert client.get("/api/device/diagnostics").json()["presence"]["daemon"]["state"] == "running"
    with pytest.raises(ValueError):
        Settings(database_path=tmp_path / "bad.db", daemon_watchdog="maybe")
    mock = create_app(Settings(database_path=tmp_path / "mock.db"))
    with TestClient(mock) as client:
        assert client.get("/api/device/diagnostics").json()["presence"]["daemon"] is None
