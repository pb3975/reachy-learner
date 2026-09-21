from __future__ import annotations

from collections import OrderedDict
from dataclasses import asdict, dataclass
from enum import StrEnum
import threading
import time
from typing import Callable

from .base import DisplayPort
from .protocol import DeviceFrame, DeviceMode


class ConnectionLifecycle(StrEnum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    STALE = "stale/timed-out"
    RECOVERING = "recovering"


@dataclass(slots=True)
class DeviceConnectionDiagnostic:
    client_id: str
    mode: DeviceMode
    lifecycle: ConnectionLifecycle
    connected_at: float
    last_seen: float
    last_sent_revision: int | None = None
    last_acknowledged_revision: int | None = None
    retry_count: int = 0
    last_error: str | None = None


class EmulatorDisplay(DisplayPort):
    """In-memory display boundary; WebSocket delivery is an adapter above it."""

    def __init__(self) -> None:
        self.latest_frame: DeviceFrame | None = None
        self.generation = 0
        self._lock = threading.Lock()

    def render(self, frame: DeviceFrame) -> None:
        with self._lock:
            if self.latest_frame != frame:
                self.latest_frame = frame
                self.generation += 1


class DeviceHub:
    def __init__(self, *, stale_seconds: float, max_retries: int, clock: Callable[[], float] = time.monotonic, action_cache_size: int = 512) -> None:
        self.stale_seconds = stale_seconds
        self.max_retries = max_retries
        self.clock = clock
        self.action_cache_size = action_cache_size
        self._connections: dict[str, DeviceConnectionDiagnostic] = {}
        self._action_results: OrderedDict[tuple[str, str], dict[str, object]] = OrderedDict()
        self._lock = threading.Lock()

    def connect(self, client_id: str, mode: DeviceMode) -> DeviceConnectionDiagnostic:
        now = self.clock()
        with self._lock:
            existing = self._connections.get(client_id)
            diagnostic = DeviceConnectionDiagnostic(
                client_id=client_id, mode=mode,
                lifecycle=ConnectionLifecycle.RECOVERING if existing else ConnectionLifecycle.CONNECTING,
                connected_at=now, last_seen=now,
                last_acknowledged_revision=existing.last_acknowledged_revision if existing else None,
                retry_count=existing.retry_count if existing else 0,
                last_error=existing.last_error if existing else None,
            )
            self._connections[client_id] = diagnostic
            return diagnostic

    def disconnect(
        self,
        client_id: str,
        error: str | None = None,
        *,
        expected: DeviceConnectionDiagnostic | None = None,
    ) -> None:
        with self._lock:
            diagnostic = self._connections.get(client_id)
            if diagnostic and (expected is None or diagnostic is expected):
                diagnostic.lifecycle = ConnectionLifecycle.DISCONNECTED
                diagnostic.last_seen = self.clock()
                if error:
                    diagnostic.last_error = error[:160]

    def seen(self, client_id: str) -> None:
        with self._lock:
            diagnostic = self._connections[client_id]
            diagnostic.last_seen = self.clock()
            if diagnostic.lifecycle is ConnectionLifecycle.STALE:
                diagnostic.lifecycle = ConnectionLifecycle.RECOVERING

    def sent(self, client_id: str, revision: int, *, retry: bool = False) -> None:
        with self._lock:
            diagnostic = self._connections[client_id]
            diagnostic.last_sent_revision = revision
            if retry:
                diagnostic.retry_count = min(diagnostic.retry_count + 1, self.max_retries)

    def error(self, client_id: str, detail: str) -> None:
        with self._lock:
            diagnostic = self._connections.get(client_id)
            if diagnostic:
                diagnostic.last_error = detail[:160]

    def acknowledge(self, client_id: str, revision: int) -> dict[str, object]:
        with self._lock:
            diagnostic = self._connections[client_id]
            diagnostic.last_seen = self.clock()
            if diagnostic.last_acknowledged_revision == revision:
                diagnostic.retry_count = 0
                diagnostic.lifecycle = ConnectionLifecycle.CONNECTED
                diagnostic.last_error = None
                return {"accepted": False, "duplicate": True, "stale": False}
            if diagnostic.last_sent_revision is None or revision != diagnostic.last_sent_revision:
                return {"accepted": False, "duplicate": False, "stale": True}
            diagnostic.last_acknowledged_revision = revision
            diagnostic.retry_count = 0
            diagnostic.lifecycle = ConnectionLifecycle.CONNECTED
            diagnostic.last_error = None
            return {"accepted": True, "duplicate": False, "stale": False}

    def refresh(self) -> None:
        now = self.clock()
        with self._lock:
            for diagnostic in self._connections.values():
                if diagnostic.lifecycle not in {ConnectionLifecycle.DISCONNECTED, ConnectionLifecycle.STALE} and now - diagnostic.last_seen >= self.stale_seconds:
                    diagnostic.lifecycle = ConnectionLifecycle.STALE
                    diagnostic.last_error = "Heartbeat timed out"

    def cached_action(self, client_id: str, action_id: str) -> dict[str, object] | None:
        with self._lock:
            value = self._action_results.get((client_id, action_id))
            return dict(value) if value else None

    def cache_action(self, client_id: str, action_id: str, result: dict[str, object]) -> None:
        with self._lock:
            key = (client_id, action_id)
            self._action_results[key] = dict(result)
            self._action_results.move_to_end(key)
            while len(self._action_results) > self.action_cache_size:
                self._action_results.popitem(last=False)

    def diagnostics(self) -> dict[str, object]:
        self.refresh()
        now = self.clock()
        with self._lock:
            connections = []
            for value in sorted(self._connections.values(), key=lambda item: item.client_id):
                item = asdict(value)
                item["mode"] = value.mode.value
                item["lifecycle"] = value.lifecycle.value
                item["last_seen_age_seconds"] = round(max(0.0, now - value.last_seen), 3)
                item["last_seen_monotonic_seconds"] = round(value.last_seen, 3)
                item.pop("connected_at")
                item.pop("last_seen")
                connections.append(item)
            return {"connections": connections, "connection_count": sum(item["lifecycle"] != "disconnected" for item in connections)}

    def lifecycle(self, client_id: str) -> ConnectionLifecycle:
        with self._lock:
            return self._connections[client_id].lifecycle
