"""One owner of Reachy's head at a time.

Four things want to move the head: the named behavior a lesson event asks
for, a recorded move (emote or dance) standing in for that behavior, face
tracking, and idle life. `HeadArbiter` grants the head to at most one of them
and preempts anything weaker: behavior wins, then move, then tracking, then
idle. A grant may carry a hold time so a short behavior keeps the head for a
moment after its goto finished; the hold expires by itself so tracking can
resume without anyone remembering to release.

The arbiter never moves the robot. Every port asks it before commanding the
adapter and releases when done; preempted owners are told through their
callback so they can cancel what they started.
"""
from __future__ import annotations

from enum import StrEnum
import threading
import time
from typing import Any, Callable


class HeadOwner(StrEnum):
    BEHAVIOR = "behavior"
    MOVE = "move"
    TRACKING = "tracking"
    IDLE = "idle"


PRIORITY: dict[HeadOwner, int] = {
    HeadOwner.BEHAVIOR: 4,
    HeadOwner.MOVE: 3,
    HeadOwner.TRACKING: 2,
    HeadOwner.IDLE: 1,
}
MAX_HOLD_SECONDS = 30.0
MAX_HISTORY = 16


class HeadArbiter:
    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self._lock = threading.Lock()
        self._owner: HeadOwner | None = None
        self._expires_at: float | None = None
        self._preempt: dict[HeadOwner, Callable[[], None]] = {}
        self.grants = 0
        self.refusals = 0
        self.preemptions = 0
        self.history: list[str] = []

    def on_preempt(self, owner: HeadOwner, callback: Callable[[], None]) -> None:
        """Register what to cancel when `owner` loses the head to something stronger."""
        with self._lock:
            self._preempt[owner] = callback

    def _expire(self) -> None:
        if self._owner is not None and self._expires_at is not None and self.clock() >= self._expires_at:
            self._owner = None
            self._expires_at = None

    @property
    def owner(self) -> HeadOwner | None:
        with self._lock:
            self._expire()
            return self._owner

    def owned_by(self, owner: HeadOwner) -> bool:
        return self.owner is owner

    def free_for(self, owner: HeadOwner) -> bool:
        """Would `owner` be granted the head right now, without taking it?"""
        with self._lock:
            self._expire()
            return self._owner is None or self._owner is owner or PRIORITY[owner] > PRIORITY[self._owner]

    def claim(self, owner: HeadOwner, *, hold_seconds: float | None = None) -> bool:
        """Take the head for `owner`; preempts weaker owners, refuses stronger ones."""
        if owner not in PRIORITY:
            raise ValueError("Unknown head owner")
        if hold_seconds is not None and not 0.0 < float(hold_seconds) <= MAX_HOLD_SECONDS:
            raise ValueError(f"hold_seconds must be between 0 and {MAX_HOLD_SECONDS:g}")
        preempted: Callable[[], None] | None = None
        with self._lock:
            self._expire()
            current = self._owner
            if current is not None and current is not owner and PRIORITY[owner] <= PRIORITY[current]:
                self.refusals += 1
                return False
            if current is not None and current is not owner:
                preempted = self._preempt.get(current)
                self.preemptions += 1
                self._note(f"{current.value}->{owner.value}")
            elif current is None:
                self._note(owner.value)
            self._owner = owner
            self._expires_at = self.clock() + float(hold_seconds) if hold_seconds is not None else None
            self.grants += 1
        if preempted is not None:
            try:
                preempted()
            except Exception:  # noqa: BLE001 - a preempted owner's cleanup never blocks the winner
                pass
        return True

    def release(self, owner: HeadOwner) -> None:
        with self._lock:
            if self._owner is owner:
                self._owner = None
                self._expires_at = None

    def _note(self, text: str) -> None:
        self.history.append(text)
        del self.history[:-MAX_HISTORY]

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            self._expire()
            return {
                "owner": self._owner.value if self._owner is not None else None,
                "hold_remaining_seconds": (
                    round(max(0.0, self._expires_at - self.clock()), 2) if self._expires_at is not None else None
                ),
                "grants": self.grants,
                "refusals": self.refusals,
                "preemptions": self.preemptions,
                "recent": list(self.history[-8:]),
            }


__all__ = ["HeadArbiter", "HeadOwner", "PRIORITY", "MAX_HOLD_SECONDS"]
