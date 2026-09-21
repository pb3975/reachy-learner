"""Reachy daemon health and a deliberate, bounded restart of its user unit.

The official daemon keeps its unit `active` after a motor communication
error ("No response from the robot for the last second") and never
reconnects: every later move, aim, and behavior fails with "daemon
unavailable" until someone restarts the unit. On 2026-09-05 that state lasted
from 13:01 until the next morning, so a whole afternoon of lessons ran with a
robot that never moved.

`DaemonMonitor` asks the daemon's loopback status endpoint (`/api/daemon/status`)
at most every `probe_interval_seconds` and reports `running`, `error`,
`unreachable`, or `unknown`. With the watchdog enabled it restarts the user
unit (`systemctl --user restart reachy-mini-daemon.service`, the same command
the operator runs by hand) when the daemon reports `error`, at most once per
`cooldown_seconds`, never while a recorded move is playing, and records every
check and outcome for the diagnostics. It never edits the unit, never
reboots anything else, and is off unless `REACHY_BUDDY_DAEMON_WATCHDOG=on`.
"""
from __future__ import annotations

import json
import subprocess
import threading
import time
from typing import Any, Callable
from urllib.error import URLError
from urllib.request import urlopen


DAEMON_UNIT = "reachy-mini-daemon.service"
STATES = ("running", "error", "unreachable", "unknown")
DEFAULT_PROBE_INTERVAL_SECONDS = 30.0
DEFAULT_WATCHDOG_INTERVAL_SECONDS = 60.0
DEFAULT_COOLDOWN_SECONDS = 300.0
MAX_ERROR = 120
Prober = Callable[[], dict[str, Any]]
Restarter = Callable[[], str | None]


def http_prober(port: int, timeout_seconds: float = 3.0) -> Prober:
    """Read the daemon's own status document from loopback; failures raise."""
    url = f"http://127.0.0.1:{int(port)}/api/daemon/status"

    def probe() -> dict[str, Any]:
        with urlopen(url, timeout=timeout_seconds) as response:  # noqa: S310 - fixed loopback URL
            document = json.loads(response.read().decode("utf-8"))
        if not isinstance(document, dict):
            raise ValueError("daemon status is not an object")
        return document

    return probe


def systemctl_restarter(unit: str = DAEMON_UNIT) -> Restarter:
    """Restart the daemon's user unit; returns an error string or None."""

    def restart() -> str | None:
        try:
            result = subprocess.run(
                ["systemctl", "--user", "restart", unit],
                capture_output=True,
                text=True,
                timeout=40,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return f"restart failed: {str(exc)[:80]}"
        if result.returncode != 0:
            return f"restart failed: {(result.stderr or result.stdout).strip()[:80]}"
        return None

    return restart


class DaemonMonitor:
    def __init__(
        self,
        prober: Prober | None,
        *,
        restarter: Restarter | None = None,
        clock: Callable[[], float] = time.monotonic,
        probe_interval_seconds: float = DEFAULT_PROBE_INTERVAL_SECONDS,
        cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
    ) -> None:
        if not 1.0 <= float(probe_interval_seconds) <= 600.0:
            raise ValueError("probe_interval_seconds must be between 1 and 600 seconds")
        if not 30.0 <= float(cooldown_seconds) <= 86400.0:
            raise ValueError("cooldown_seconds must be between 30 seconds and one day")
        self.prober = prober
        self.restarter = restarter
        self.clock = clock
        self.probe_interval_seconds = float(probe_interval_seconds)
        self.cooldown_seconds = float(cooldown_seconds)
        self._lock = threading.Lock()
        self._state = "unknown"
        self._error: str | None = None
        self._probed_at: float | None = None
        self.probes = 0
        self.restarts = 0
        self.last_restart_at: float | None = None
        self.last_restart_outcome: str | None = None
        self.watchdog_checks = 0
        self.watchdog_interval_seconds: float | None = None
        self.busy: Callable[[], bool] = lambda: False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # Called after a restart so the adapter can drop its stale connection at once.
        self.on_restarted: Callable[[], None] | None = None

    @property
    def available(self) -> bool:
        return self.prober is not None

    def probe(self, *, force: bool = False) -> str:
        with self._lock:
            fresh = self._probed_at is not None and self.clock() - self._probed_at < self.probe_interval_seconds
            if fresh and not force:
                return self._state
            self._state, self._error = self._probe_now()
            self._probed_at = self.clock()
            return self._state

    def _probe_now(self) -> tuple[str, str | None]:
        self.probes += 1
        if self.prober is None:
            return "unknown", "no daemon prober"
        try:
            document = self.prober()
        except (URLError, OSError, ValueError, TimeoutError) as exc:
            return "unreachable", str(exc)[:MAX_ERROR]
        except Exception as exc:  # noqa: BLE001 - a broken prober is a diagnostic
            return "unknown", str(exc)[:MAX_ERROR]
        state = str(document.get("state", "unknown"))
        error = document.get("error")
        if state == "error" or error:
            return "error", (str(error) if error else "daemon reports an error")[:MAX_ERROR]
        if state == "running":
            return "running", None
        return "unknown", f"daemon state {state}"[:MAX_ERROR]

    def restart(self) -> str:
        """Restart the daemon unit now; one of restarted, failed, unavailable."""
        if self.restarter is None:
            return "unavailable"
        error = self.restarter()
        outcome = "restarted" if error is None else "failed"
        with self._lock:
            self.restarts += 1
            self.last_restart_at = self.clock()
            self.last_restart_outcome = outcome if error is None else f"{outcome}: {error}"[:MAX_ERROR]
            self._probed_at = None  # the next probe must ask again
        if error is None and self.on_restarted is not None:
            try:
                self.on_restarted()
            except Exception:  # noqa: BLE001
                pass
        return outcome

    def watchdog_check(self) -> str | None:
        """One cycle: restart a daemon that reports `error`, honouring cooldown and busy."""
        self.watchdog_checks += 1
        try:
            if self.busy():
                return None
        except Exception:  # noqa: BLE001
            return None
        if self.probe(force=True) != "error":
            return None
        if self.last_restart_at is not None and self.clock() - self.last_restart_at < self.cooldown_seconds:
            return None
        return self.restart()

    def start_watchdog(
        self,
        *,
        interval_seconds: float = DEFAULT_WATCHDOG_INTERVAL_SECONDS,
        busy: Callable[[], bool] | None = None,
    ) -> None:
        if not 5.0 <= float(interval_seconds) <= 3600.0:
            raise ValueError("watchdog interval must be between 5 and 3600 seconds")
        if self.prober is None or self.restarter is None or self._thread is not None:
            return
        self.watchdog_interval_seconds = float(interval_seconds)
        if busy is not None:
            self.busy = busy
        self._stop.clear()
        self._thread = threading.Thread(target=self._watch, name="reachy-daemon-watchdog", daemon=True)
        self._thread.start()

    def stop_watchdog(self) -> None:
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout=2.0)

    def _watch(self) -> None:
        interval = self.watchdog_interval_seconds or DEFAULT_WATCHDOG_INTERVAL_SECONDS
        while not self._stop.wait(interval):
            try:
                self.watchdog_check()
            except Exception:  # noqa: BLE001 - the watchdog thread must survive anything
                pass

    def snapshot(self, *, probe: bool = True) -> dict[str, Any]:
        state = self.probe() if probe else self._state
        with self._lock:
            return {
                "available": self.available,
                "state": state,
                "error": self._error,
                "probed_seconds_ago": round(self.clock() - self._probed_at, 1) if self._probed_at is not None else None,
                "probes": self.probes,
                "watchdog": {
                    "enabled": self._thread is not None,
                    "interval_seconds": self.watchdog_interval_seconds,
                    "cooldown_seconds": self.cooldown_seconds,
                    "checks": self.watchdog_checks,
                    "restarts": self.restarts,
                    "last_outcome": self.last_restart_outcome,
                    "last_restart_seconds_ago": (
                        round(self.clock() - self.last_restart_at, 1) if self.last_restart_at is not None else None
                    ),
                },
            }


__all__ = ["DAEMON_UNIT", "DaemonMonitor", "STATES", "http_prober", "systemctl_restarter"]
