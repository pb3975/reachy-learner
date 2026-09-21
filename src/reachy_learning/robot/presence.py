"""Presence: recorded moves at lesson moments, their sounds, and idle life.

`PresenceDirector` sits between the presentation coordinator and the robot
adapter. Lesson code and the coordinator still speak in named behaviors and
event kinds; the director decides, from the reviewed move catalog and a
per-session seed, whether a lesson moment gets a recorded move instead of the
plain behavior goto, arms that move's sound for the speaker, and keeps the
head arbiter honest about who owns the head.

Sound policy (documented in docs/robot-moves.md): a move's native sound is
prepended to the spoken line exactly like a procedural cue, inside the same
playback and therefore under the speaker side of the audio turn lock. It
never overlaps speech or a microphone turn and needs no extra device turn.
The motion itself starts as the event activates, so sound and motion line up
the way the recording intended, and the spoken line follows the sound.

`PresenceRobot` wraps the adapter as a `RobotPort`: a `perform` that the
director armed plays the move; any other `perform` cancels a move in flight
(the arbiter grants the behavior) and does the plain goto. `IdleLife` plays
tiny procedural motions between lesson events while nothing owns the head,
no microphone turn is open, and nothing is speaking.
"""
from __future__ import annotations

from collections import deque
import random
import threading
import time
from typing import Any, Callable, Protocol

from reachy_learning.audio.cues import SoundCuePort
from reachy_learning.audio.ports import AudioClip

from .arbiter import HeadArbiter, HeadOwner
from .base import RobotPort
from .behaviors import RobotBehavior
from .motions import IDLE_MOTIONS, IdleStep, idle_motion
from .moves import MOMENT_BEHAVIORS, MOMENT_SOUND, MoveCatalog, MoveEntry, MoveMoment, MovePort, MoveSelector


MAX_RECENT = 12
# A plain behavior goto owns the head for its duration plus this hold so a
# nod is not immediately steered away by tracking.
BEHAVIOR_HOLD_SECONDS = 0.4
MOVE_HOLD_SLACK_SECONDS = 1.5

# Presentation event kinds → lesson moments. Kinds not listed get no move.
KIND_MOMENTS: dict[str, MoveMoment] = {
    "question": MoveMoment.QUESTION,
    "review_question": MoveMoment.QUESTION,
    "asl_reference_card": MoveMoment.QUESTION,
    "review_asl_reference_card": MoveMoment.QUESTION,
    "hint": MoveMoment.HINT,
    "break": MoveMoment.BREAK,
    "segment_transition": MoveMoment.CELEBRATE,
    "review_introduction": MoveMoment.CELEBRATE,
    "session_summary": MoveMoment.SUMMARY,
    "mixed_session_summary": MoveMoment.SUMMARY,
    "voice_nudge": MoveMoment.PROMPT,
    "voice_echo": MoveMoment.PROMPT,
    "voice_confirm": MoveMoment.PROMPT,
}


def moment_for_event(kind: str, behavior: RobotBehavior) -> MoveMoment | None:
    """The lesson moment of a presentation event, or None when no move applies."""
    moment = KIND_MOMENTS.get(kind)
    if moment is None:
        return None  # anything unlisted keeps the plain behavior
    if behavior not in MOMENT_BEHAVIORS[moment]:
        # The engine speaks the feedback and the next item in one line, so a
        # "question" carrying SUCCESS is the correct-answer moment, ENCOURAGE the
        # incorrect one, and CELEBRATE (after ASL practice) the celebration.
        if behavior is RobotBehavior.SUCCESS:
            return MoveMoment.CORRECT
        if behavior is RobotBehavior.ENCOURAGE and moment is MoveMoment.QUESTION:
            return MoveMoment.INCORRECT
        if behavior is RobotBehavior.CELEBRATE:
            return MoveMoment.CELEBRATE
        return None
    return moment


class HeadMotionPort(Protocol):
    """What the director needs from an adapter besides `RobotPort`."""

    def play_move(
        self,
        entry: MoveEntry,
        trajectory: dict[str, Any],
        on_finished: Callable[[str | None], None],
        *,
        behavior: RobotBehavior | None = None,
    ) -> bool: ...

    def cancel_move(self) -> None: ...

    def play_idle(self, name: str, steps: tuple[IdleStep, ...], on_finished: Callable[[str | None], None]) -> bool: ...


class PresenceDirector:
    def __init__(
        self,
        *,
        catalog: MoveCatalog | None,
        mover: HeadMotionPort | MovePort | None,
        arbiter: HeadArbiter,
        enabled: bool = False,
        enabled_moments: frozenset[MoveMoment] | None = None,
        base_seed: int = 0,
        session_id: Callable[[], Any] = lambda: None,
        audio_busy: Callable[[], bool] = lambda: False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.catalog = catalog
        self.mover = mover
        self.arbiter = arbiter
        self.enabled = bool(enabled) and catalog is not None and mover is not None
        self.enabled_moments = enabled_moments if enabled_moments is not None else frozenset(MoveMoment)
        self.base_seed = int(base_seed)
        self.session_id = session_id
        self.audio_busy = audio_busy
        self.clock = clock
        self.selector = MoveSelector(catalog, seed=base_seed, enabled_moments=self.enabled_moments) if catalog else None
        self._lock = threading.Lock()
        self._seen_session: Any = None
        self._armed: tuple[RobotBehavior, MoveEntry] | None = None
        self._armed_sound: tuple[RobotBehavior, AudioClip] | None = None
        self.current: str | None = None
        self.recent: deque[dict[str, Any]] = deque(maxlen=MAX_RECENT)
        self.played = 0
        self.failures = 0
        self.last_error: str | None = None
        arbiter.on_preempt(HeadOwner.MOVE, self._preempted)

    # ---- presentation hook ---------------------------------------------------------
    def on_activate(self, event: Any) -> None:
        """Called by the coordinator before it performs the event's behavior."""
        kind = str(getattr(event, "kind", ""))
        behavior = getattr(event, "robot_behavior", None)
        with self._lock:
            self._armed = None
            self._armed_sound = None
            if not self.enabled or self.selector is None or not isinstance(behavior, RobotBehavior):
                return
            self._sync_session()
            moment = moment_for_event(kind, behavior)
            if moment is None or moment is MoveMoment.IDLE:
                return
            entry = self.selector.choose(moment)
            if entry is None:
                return
            self._armed = (behavior, entry)
            sound = self.catalog.sound(entry.name) if self.catalog is not None and MOMENT_SOUND.get(moment, True) else None
            if sound is not None:
                self._armed_sound = (behavior, sound)

    def _sync_session(self) -> None:
        current = self.session_id()
        if current != self._seen_session and self.selector is not None:
            self._seen_session = current
            self.selector.reseed(random.Random(f"{self.base_seed}:{current}").getrandbits(32))

    def take_sound(self, behavior: RobotBehavior) -> AudioClip | None:
        """The armed move's sound for this behavior, once; None otherwise."""
        with self._lock:
            armed, self._armed_sound = self._armed_sound, None
            if armed is None or armed[0] is not behavior:
                self._armed_sound = armed
                return None
            return armed[1]

    # ---- robot side ------------------------------------------------------------------
    def perform(self, behavior: RobotBehavior) -> bool:
        """Play the armed move for `behavior` if there is one; True when a move took the head."""
        with self._lock:
            armed, self._armed = self._armed, None
        if armed is None or armed[0] is not behavior or self.mover is None:
            return False
        return self._start(armed[1], reason=f"{behavior.value}", behavior=behavior)

    def _start(self, entry: MoveEntry, *, reason: str, behavior: RobotBehavior | None = None) -> bool:
        if self.catalog is None or self.mover is None:
            return False
        hold = entry.duration_seconds + MOVE_HOLD_SLACK_SECONDS
        if self.current is not None:
            self.mover.cancel_move()  # a newer moment replaces a move still in flight
        if not self.arbiter.claim(HeadOwner.MOVE, hold_seconds=min(hold, 30.0)):
            self.failures += 1
            self.last_error = "head is owned by a behavior"
            return False
        trajectory = self.catalog.trajectory(entry.name)
        started_at = self.clock()

        def finished(detail: str | None) -> None:
            with self._lock:
                self.current = None
                if detail is None:
                    self.played += 1
                else:
                    self.failures += 1
                    self.last_error = detail[:120]
                self.recent.append(
                    {
                        "move": entry.name,
                        "reason": reason,
                        "outcome": "completed" if detail is None else detail[:60],
                        "seconds": round(self.clock() - started_at, 2),
                    }
                )
            self.arbiter.release(HeadOwner.MOVE)

        with self._lock:
            self.current = entry.name
        if not self.mover.play_move(entry, trajectory, finished, behavior=behavior):
            with self._lock:
                self.current = None
                self.failures += 1
                self.last_error = "robot refused the move"
            self.arbiter.release(HeadOwner.MOVE)
            return False
        return True

    def _preempted(self) -> None:
        if self.mover is not None:
            self.mover.cancel_move()

    def preview(self, name: str) -> tuple[MoveEntry, AudioClip | None]:
        """Play one allowlisted move now (console). Refused while audio is busy."""
        if self.catalog is None or self.mover is None:
            raise RuntimeError("Recorded moves are not available on this server")
        if name not in self.catalog:
            raise KeyError(name)
        if self.audio_busy():
            raise RuntimeError("Reachy is speaking or listening; try again in a moment")
        entry = self.catalog.entry(name)
        if not self._start(entry, reason="preview"):
            raise RuntimeError(self.last_error or "the robot could not take the move")
        return entry, self.catalog.sound(name)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self.enabled,
                "catalog_size": len(self.catalog) if self.catalog is not None else 0,
                "enabled_moments": sorted(moment.value for moment in self.enabled_moments),
                "current": self.current,
                "played": self.played,
                "failures": self.failures,
                "last_error": self.last_error,
                "recent": list(self.recent),
                "seed": self.selector.seed if self.selector is not None else None,
            }


class MoveSoundCues(SoundCuePort):
    """Cue port that plays an armed move's native sound instead of the procedural cue."""

    def __init__(self, inner: SoundCuePort, director: PresenceDirector) -> None:
        self.inner = inner
        self.director = director
        self.move_sounds = 0

    def cue_for(self, behavior: RobotBehavior) -> AudioClip | None:
        clip = self.director.take_sound(behavior)
        if clip is not None:
            self.move_sounds += 1
            return clip
        return self.inner.cue_for(behavior)

    def names(self) -> list[str]:
        return self.inner.names()

    def describe(self) -> dict[str, Any]:
        return {**self.inner.describe(), "move_sounds": self.move_sounds}


class PresenceRobot(RobotPort):
    """RobotPort decorator: behaviors go through the arbiter; armed moves replace them."""

    def __init__(
        self,
        inner: RobotPort,
        *,
        arbiter: HeadArbiter,
        director: PresenceDirector | None = None,
        on_behavior: Callable[[RobotBehavior, bool], None] | None = None,
        hold_seconds: float = BEHAVIOR_HOLD_SECONDS,
    ) -> None:
        self.inner = inner
        self.arbiter = arbiter
        self.director = director
        # Called with (behavior, move_played) after every request.
        self.on_behavior = on_behavior
        self.hold_seconds = float(hold_seconds)
        self.moves_instead = 0
        self._requested: RobotBehavior | None = None

    @property
    def current_behavior(self) -> RobotBehavior:
        # While a move stands in for a behavior the inner adapter may not have
        # updated yet; the requested behavior is what the lesson asked for.
        return self._requested if self._requested is not None else self.inner.current_behavior

    def perform(self, behavior: RobotBehavior) -> None:
        if not isinstance(behavior, RobotBehavior):
            raise ValueError("Presence robot requires a named RobotBehavior")
        self._requested = behavior
        # A new lesson behavior supersedes the previous one's hold, so the move
        # that stands in for it (if any) can take the head right away.
        self.arbiter.release(HeadOwner.BEHAVIOR)
        if self.director is not None and self.director.perform(behavior):
            self.moves_instead += 1
            if not hasattr(self.inner, "play_move"):
                self.inner.perform(behavior)  # a plain adapter still needs the behavior itself
            if self.on_behavior is not None:
                self.on_behavior(behavior, True)
            return
        # A behavior always wins the head; the claim preempts a move, tracking, or idle.
        duration = float(getattr(self.inner, "duration_seconds", 0.6))
        self.arbiter.claim(HeadOwner.BEHAVIOR, hold_seconds=duration + self.hold_seconds)
        self.inner.perform(behavior)
        if self.on_behavior is not None:
            self.on_behavior(behavior, False)

    def diagnostics(self) -> dict[str, Any]:
        inner = getattr(self.inner, "diagnostics", None)
        return {**(inner() if callable(inner) else {}), "moves_instead_of_behaviors": self.moves_instead}

    def close(self) -> None:
        self.inner.close()


class IdleLife:
    """Tiny procedural motions between lesson events, paced by a seeded timer."""

    def __init__(
        self,
        *,
        mover: HeadMotionPort | None,
        arbiter: HeadArbiter,
        allowed: Callable[[], bool],
        seed: int = 0,
        min_interval_seconds: float = 5.0,
        max_interval_seconds: float = 11.0,
        clock: Callable[[], float] = time.monotonic,
        names: tuple[str, ...] = tuple(IDLE_MOTIONS),
        tracking_quiet: Callable[[], bool] = lambda: False,
    ) -> None:
        if not 1.0 <= float(min_interval_seconds) <= float(max_interval_seconds) <= 120.0:
            raise ValueError("Idle intervals must be between 1 and 120 seconds and ordered")
        for name in names:
            idle_motion(name)  # validates bounds
        self.mover = mover
        self.arbiter = arbiter
        self.allowed = allowed
        self.clock = clock
        # While tracking holds the head but the face is centred and still, an
        # idle motion may borrow the head: it composes on the tracking turn.
        self.tracking_quiet = tracking_quiet
        self.borrowed = 0
        self.names = tuple(names)
        self.min_interval = float(min_interval_seconds)
        self.max_interval = float(max_interval_seconds)
        self._rng = random.Random(seed)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._busy = False
        self._last_name: str | None = None
        self.next_at: float = clock() + self._interval()
        self.played = 0
        self.skipped = 0
        self.last: str | None = None
        self.enabled = False
        arbiter.on_preempt(HeadOwner.IDLE, self._preempted)

    def _interval(self) -> float:
        return self._rng.uniform(self.min_interval, self.max_interval)

    def _preempted(self) -> None:
        with self._lock:
            self._busy = False

    def start(self) -> None:
        with self._lock:
            if self._thread is not None or self.mover is None:
                return
            self.enabled = True
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="reachy-idle-life", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            thread, self._thread = self._thread, None
            self.enabled = False
            self._stop.set()
        if thread is not None:
            thread.join(timeout=2.0)

    def tick(self) -> str | None:
        """One scheduler step; returns the idle motion started, if any (tests call this directly)."""
        now = self.clock()
        if now < self.next_at or self.mover is None:
            return None
        with self._lock:
            if self._busy:
                return None
        owner = self.arbiter.owner
        borrow = owner is HeadOwner.TRACKING and self.tracking_quiet()
        if not self.allowed() or (owner is not None and not borrow):
            self.skipped += 1
            self.next_at = now + 1.0
            return None
        choices = [name for name in self.names if name != self._last_name] or list(self.names)
        name = self._rng.choice(choices)
        steps = idle_motion(name)
        hold = sum(seconds for _, seconds in steps) + 1.0
        if not borrow and not self.arbiter.claim(HeadOwner.IDLE, hold_seconds=hold):
            self.skipped += 1
            self.next_at = now + 1.0
            return None
        if borrow:
            self.borrowed += 1

        def finished(detail: str | None) -> None:
            with self._lock:
                self._busy = False
                if detail is None:
                    self.played += 1
            if not borrow:
                self.arbiter.release(HeadOwner.IDLE)

        with self._lock:
            self._busy = True
        if not self.mover.play_idle(name, steps, finished):
            with self._lock:
                self._busy = False
            if not borrow:
                self.arbiter.release(HeadOwner.IDLE)
            self.skipped += 1
            self.next_at = now + 1.0
            return None
        self._last_name = name
        self.last = name
        self.next_at = now + hold + self._interval()
        return name

    def _run(self) -> None:
        while not self._stop.wait(0.25):
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - idle life must never take anything down
                pass

    def snapshot(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "played": self.played,
            "borrowed_from_tracking": self.borrowed,
            "skipped": self.skipped,
            "last": self.last,
            "next_in_seconds": round(max(0.0, self.next_at - self.clock()), 1),
            "motions": list(self.names),
        }


__all__ = [
    "BEHAVIOR_HOLD_SECONDS",
    "IdleLife",
    "KIND_MOMENTS",
    "MoveSoundCues",
    "PresenceDirector",
    "PresenceRobot",
    "moment_for_event",
]
