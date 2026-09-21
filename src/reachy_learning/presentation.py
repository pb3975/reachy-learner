from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
from enum import StrEnum
import time
from typing import Any, Callable

from reachy_learning.robot.base import RobotPort
from reachy_learning.robot.behaviors import RobotBehavior
from reachy_learning.speech.output import SpeechOutputPort
from reachy_learning.speech.voice import VoiceProfile


class PresentationLifecycle(StrEnum):
    QUEUED = "queued"
    SPEAKING = "speaking"
    PAUSED = "paused"
    COMPLETED = "completed"
    INTERRUPTED = "interrupted"


TERMINAL_PRESENTATION_STATES = {
    PresentationLifecycle.COMPLETED,
    PresentationLifecycle.INTERRUPTED,
}


@dataclass(frozen=True, slots=True)
class PresentationEvent:
    revision: int
    kind: str
    spoken_text: str
    display_text: str
    robot_behavior: RobotBehavior
    voice_profile_id: str
    lifecycle: PresentationLifecycle = PresentationLifecycle.QUEUED

    def public_dict(self) -> dict[str, Any]:
        return {
            "revision": self.revision,
            "kind": self.kind,
            "spoken_text": self.spoken_text,
            "display_text": self.display_text,
            "text": self.display_text,
            "robot_behavior": self.robot_behavior,
            "voice_profile_id": self.voice_profile_id,
            "lifecycle": self.lifecycle,
        }


@dataclass(frozen=True, slots=True)
class PresentationAcknowledgement:
    accepted: bool
    duplicate: bool = False
    stale: bool = False

    def public_dict(self) -> dict[str, bool]:
        return {
            "accepted": self.accepted,
            "duplicate": self.duplicate,
            "stale": self.stale,
        }


class PresentationCoordinator:
    """Orders learner-facing events and validates asynchronous browser callbacks."""

    def __init__(
        self,
        *,
        robot: RobotPort,
        speech_output: SpeechOutputPort,
        voice_profile: VoiceProfile,
        watchdog_seconds: float = 20.0,
        clock: Callable[[], float] = time.monotonic,
        owner_kind: str = "browser",
    ) -> None:
        if watchdog_seconds <= 0:
            raise ValueError("Presentation watchdog must be greater than zero")
        self.robot = robot
        self.speech_output = speech_output
        self.voice_profile = voice_profile
        self.watchdog_seconds = float(watchdog_seconds)
        self.clock = clock
        if owner_kind not in {"browser", "fake_reachy_speaker", "reachy_speaker"}:
            raise ValueError("Unknown presentation owner kind")
        self.owner_kind = owner_kind
        self._next_revision = 1
        self._pending: deque[PresentationEvent] = deque()
        self.active: PresentationEvent | None = None
        self.owner_client_id: str | None = None
        self.resolved_voice: dict[str, Any] | None = None
        self.last_interruption: dict[str, Any] | None = None
        self.last_error: dict[str, Any] | None = None
        self._deadline: float | None = None
        self._last_ack: tuple[int, str] | None = None
        self._cancel_capture: Callable[[], None] | None = None
        # Called after an active event settles (completed, error, or timeout);
        # never for a replacement interruption. Failures never reach the caller.
        self.on_settled: Callable[[PresentationEvent, str], None] | None = None
        # Called just before an event becomes active, ahead of the robot
        # behavior and the speech request, so presence adapters can arm a
        # recorded move and its sound for this event. Failures never reach here.
        self.on_activate: Callable[[PresentationEvent], None] | None = None

    def set_capture_canceller(self, callback: Callable[[], None]) -> None:
        """Cancel an emulated capture whenever a new audio turn takes ownership."""
        self._cancel_capture = callback

    @property
    def input_gated(self) -> bool:
        self.expire_watchdog()
        return self.active is not None and self.active.lifecycle not in (
            TERMINAL_PRESENTATION_STATES
        )

    def enqueue(
        self,
        *,
        kind: str,
        spoken_text: str,
        display_text: str,
        robot_behavior: RobotBehavior,
        replace_active: bool = False,
    ) -> PresentationEvent:
        if not kind.strip() or not spoken_text.strip() or not display_text.strip():
            raise ValueError("Presentation kind and text cannot be empty")
        if not isinstance(robot_behavior, RobotBehavior):
            raise ValueError("Presentation behavior must be a named RobotBehavior")
        if replace_active:
            self.interrupt_active(reason="replaced_by_new_revision")
            self._pending.clear()
        event = PresentationEvent(
            revision=self._next_revision,
            kind=kind,
            spoken_text=spoken_text,
            display_text=display_text,
            robot_behavior=robot_behavior,
            voice_profile_id=self.voice_profile.profile_id,
        )
        self._next_revision += 1
        self._pending.append(event)
        self._activate_next()
        return event

    def acknowledge(
        self,
        *,
        revision: int,
        action: str,
        client_id: str,
        detail: str | None = None,
        resolved_voice: dict[str, Any] | None = None,
    ) -> PresentationAcknowledgement:
        self.expire_watchdog()
        event = self.active
        if event is None:
            return PresentationAcknowledgement(False, stale=True)
        if revision != event.revision:
            return PresentationAcknowledgement(False, stale=True)
        if self._last_ack == (revision, action):
            return PresentationAcknowledgement(False, duplicate=True)
        if not client_id.strip():
            raise ValueError("Presentation client ID cannot be empty")
        if self.owner_client_id is not None and self.owner_client_id != client_id:
            raise ValueError("This presentation revision belongs to another display")

        transitions = {
            "start": ({PresentationLifecycle.QUEUED}, PresentationLifecycle.SPEAKING),
            "pause": ({PresentationLifecycle.SPEAKING}, PresentationLifecycle.PAUSED),
            "resume": ({PresentationLifecycle.PAUSED}, PresentationLifecycle.SPEAKING),
            "complete": (
                {PresentationLifecycle.SPEAKING},
                PresentationLifecycle.COMPLETED,
            ),
            "error": (
                {
                    PresentationLifecycle.QUEUED,
                    PresentationLifecycle.SPEAKING,
                    PresentationLifecycle.PAUSED,
                },
                PresentationLifecycle.COMPLETED,
            ),
            "interrupt": (
                {
                    PresentationLifecycle.QUEUED,
                    PresentationLifecycle.SPEAKING,
                    PresentationLifecycle.PAUSED,
                },
                PresentationLifecycle.INTERRUPTED,
            ),
            "timeout": (
                {
                    PresentationLifecycle.QUEUED,
                    PresentationLifecycle.SPEAKING,
                    PresentationLifecycle.PAUSED,
                },
                PresentationLifecycle.COMPLETED,
            ),
        }
        if action not in transitions:
            raise ValueError(f"Unknown presentation acknowledgement: {action}")
        allowed, target = transitions[action]
        if event.lifecycle not in allowed:
            if event.lifecycle in TERMINAL_PRESENTATION_STATES and action in {
                "complete",
                "error",
                "interrupt",
                "timeout",
            }:
                return PresentationAcknowledgement(False, duplicate=True)
            raise ValueError(
                f"Cannot {action} presentation while it is {event.lifecycle}"
            )

        if action == "start":
            self._cancel_active_capture()
            self.owner_client_id = client_id
            if resolved_voice is not None:
                self.resolved_voice = self._safe_voice_diagnostic(resolved_voice)
        self._synchronize_speech_output(action, detail)
        self.active = replace(event, lifecycle=target)
        self._last_ack = (revision, action)
        if target in TERMINAL_PRESENTATION_STATES:
            self._deadline = None
            if target is PresentationLifecycle.INTERRUPTED:
                self.last_interruption = {
                    "revision": revision,
                    "reason": detail or "browser_interruption",
                }
            if action in {"error", "timeout"}:
                self.last_error = {
                    "revision": revision,
                    "detail": detail or (
                        "speech_callback_watchdog_expired"
                        if action == "timeout"
                        else "browser_speech_error"
                    ),
                }
            self._activate_next()
            if target is PresentationLifecycle.COMPLETED:
                self._notify_settled(self.active if self.active is not None and self.active.revision == revision else replace(event, lifecycle=target), action)
        elif target is PresentationLifecycle.PAUSED:
            self._deadline = None
        else:
            self._deadline = self.clock() + self.watchdog_seconds
        return PresentationAcknowledgement(True)

    def command(self, action: str) -> PresentationAcknowledgement:
        """Apply a parent/developer lifecycle command without impersonating a display."""
        event = self.active
        if event is None:
            return PresentationAcknowledgement(False, stale=True)
        transitions = {
            "pause": (PresentationLifecycle.SPEAKING, PresentationLifecycle.PAUSED),
            "resume": (PresentationLifecycle.PAUSED, PresentationLifecycle.SPEAKING),
            "stop": (None, PresentationLifecycle.INTERRUPTED),
        }
        if action not in transitions:
            raise ValueError(f"Unknown presentation control: {action}")
        source, target = transitions[action]
        if action == "stop" and event.lifecycle in TERMINAL_PRESENTATION_STATES:
            return PresentationAcknowledgement(False, duplicate=True)
        if source is not None and event.lifecycle is not source:
            raise ValueError(
                f"Cannot {action} presentation while it is {event.lifecycle}"
            )
        speech_action = "interrupt" if action == "stop" else action
        self._synchronize_speech_output(speech_action, "developer_stop" if action == "stop" else None)
        self.active = replace(event, lifecycle=target)
        if target is PresentationLifecycle.INTERRUPTED:
            self.last_interruption = {
                "revision": event.revision,
                "reason": "developer_stop",
            }
            self._deadline = None
            self._activate_next()
        elif target is PresentationLifecycle.PAUSED:
            self._deadline = None
        else:
            self._deadline = self.clock() + self.watchdog_seconds
        return PresentationAcknowledgement(True)

    def interrupt_active(self, *, reason: str) -> None:
        event = self.active
        if event is None or event.lifecycle in TERMINAL_PRESENTATION_STATES:
            return
        self._synchronize_speech_output("interrupt", reason)
        self.active = replace(event, lifecycle=PresentationLifecycle.INTERRUPTED)
        self.last_interruption = {"revision": event.revision, "reason": reason}
        self._deadline = None

    def expire_watchdog(self) -> bool:
        if (
            self.active is not None
            and self.active.lifecycle is PresentationLifecycle.PAUSED
        ):
            self._deadline = None
            return False
        if self._deadline is None or self.clock() < self._deadline:
            return False
        event = self.active
        if event is None or event.lifecycle in TERMINAL_PRESENTATION_STATES:
            self._deadline = None
            return False
        self._synchronize_speech_output(
            "timeout", "Speech callback watchdog expired; input was released."
        )
        self.active = replace(event, lifecycle=PresentationLifecycle.COMPLETED)
        self.last_error = {
            "revision": event.revision,
            "detail": "Speech callback watchdog expired; input was released.",
        }
        self._deadline = None
        self._activate_next()
        self._notify_settled(replace(event, lifecycle=PresentationLifecycle.COMPLETED), "timeout")
        return True

    def _notify_activate(self, event: PresentationEvent) -> None:
        callback = self.on_activate
        if callback is None:
            return
        try:
            callback(event)
        except Exception:  # noqa: BLE001 - presence must never break presentation state
            pass

    def _notify_settled(self, event: PresentationEvent, reason: str) -> None:
        callback = self.on_settled
        if callback is None:
            return
        try:
            callback(event, reason)
        except Exception:  # noqa: BLE001 - a voice-turn failure must never break presentation state
            pass

    def snapshot(self) -> dict[str, Any]:
        self.expire_watchdog()
        return {
            "active": self.active.public_dict() if self.active else None,
            "queue_depth": len(self._pending),
            "owner_client_id": self.owner_client_id,
            "watchdog_seconds": self.watchdog_seconds,
            "last_interruption": self.last_interruption,
            "last_error": self.last_error,
            "resolved_browser_voice": self.resolved_voice,
            "owner_kind": self.owner_kind,
        }

    def _activate_next(self) -> None:
        if self.active is not None and self.active.lifecycle not in (
            TERMINAL_PRESENTATION_STATES
        ):
            return
        if not self._pending:
            return
        self.active = self._pending.popleft()
        self.owner_client_id = None
        self._last_ack = None
        self._deadline = self.clock() + self.watchdog_seconds
        self._cancel_active_capture()
        self._notify_activate(self.active)
        self.robot.perform(self.active.robot_behavior)
        self.speech_output.speak(
            self.active.spoken_text,
            revision=self.active.revision,
            behavior=self.active.robot_behavior,
        )

    def _cancel_active_capture(self) -> None:
        if self._cancel_capture is not None:
            self._cancel_capture()

    def _synchronize_speech_output(self, action: str, detail: str | None = None) -> None:
        if not self.speech_output.presentation_transition(action, detail):
            raise RuntimeError(
                f"Speech output rejected synchronized presentation transition: {action}"
            )

    @staticmethod
    def _safe_voice_diagnostic(value: dict[str, Any]) -> dict[str, Any]:
        allowed = {"name", "lang", "local_service", "default", "selection"}
        return {key: value[key] for key in allowed if key in value}
