from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
import time
from typing import Any, Callable

from .output import SpeechOutputPort
from .stt import SpeechToTextError, SpeechToTextPort, Transcript, _require_speech


MAX_FAKE_HISTORY = 32
MAX_FAKE_TEXT = 320


class FakeSpeakerState(StrEnum):
    QUEUED = "queued"
    SPEAKING = "speaking"
    PAUSED = "paused"
    COMPLETED = "completed"
    INTERRUPTED = "interrupted"
    ERROR = "error"
    TIMEOUT = "timeout"


@dataclass(frozen=True, slots=True)
class FakeSpeakerCommand:
    sequence: int
    state: FakeSpeakerState
    text: str
    detail: str | None = None


class FakeReachySpeaker(SpeechOutputPort):
    def __init__(self, *, history_limit: int = MAX_FAKE_HISTORY) -> None:
        if not 1 <= history_limit <= MAX_FAKE_HISTORY:
            raise ValueError(f"Fake speaker history must be 1-{MAX_FAKE_HISTORY}")
        self.history: deque[FakeSpeakerCommand] = deque(maxlen=history_limit)
        self.state = FakeSpeakerState.COMPLETED
        self.latest_text = ""
        self.revision = 0
        self._cancel_capture: Callable[[], None] | None = None

    @property
    def active(self) -> bool:
        return self.state in {FakeSpeakerState.QUEUED, FakeSpeakerState.SPEAKING, FakeSpeakerState.PAUSED}

    def set_capture_canceller(self, callback: Callable[[], None]) -> None:
        self._cancel_capture = callback

    def speak(self, text: str, *, revision: int | None = None, behavior: Any = None) -> None:
        cleaned = text.strip()
        if not cleaned or len(cleaned) > MAX_FAKE_TEXT:
            raise ValueError(f"Fake speaker text must be 1-{MAX_FAKE_TEXT} characters")
        if self.active:
            self._record(FakeSpeakerState.INTERRUPTED, "replaced_by_new_revision")
        if self._cancel_capture:
            self._cancel_capture()
        self.revision += 1
        self.latest_text = cleaned
        self._record(FakeSpeakerState.QUEUED)

    def transition(self, action: str, detail: str | None = None) -> bool:
        transitions = {
            "start": ({FakeSpeakerState.QUEUED}, FakeSpeakerState.SPEAKING),
            "pause": ({FakeSpeakerState.SPEAKING}, FakeSpeakerState.PAUSED),
            "resume": ({FakeSpeakerState.PAUSED}, FakeSpeakerState.SPEAKING),
            "complete": ({FakeSpeakerState.SPEAKING}, FakeSpeakerState.COMPLETED),
            "interrupt": ({FakeSpeakerState.QUEUED, FakeSpeakerState.SPEAKING, FakeSpeakerState.PAUSED}, FakeSpeakerState.INTERRUPTED),
            "error": ({FakeSpeakerState.QUEUED, FakeSpeakerState.SPEAKING, FakeSpeakerState.PAUSED}, FakeSpeakerState.ERROR),
            "timeout": ({FakeSpeakerState.QUEUED, FakeSpeakerState.SPEAKING, FakeSpeakerState.PAUSED}, FakeSpeakerState.TIMEOUT),
        }
        if action not in transitions:
            raise ValueError(f"Unknown fake speaker action: {action}")
        allowed, target = transitions[action]
        if self.state not in allowed:
            return False
        self._record(target, detail)
        return True

    def presentation_transition(self, action: str, detail: str | None = None) -> bool:
        return self.transition(action, detail)

    def snapshot(self) -> dict[str, object]:
        return {
            "text": self.latest_text,
            "revision": self.revision,
            "state": self.state.value,
            "history": [asdict(item) for item in self.history],
        }

    def _record(self, state: FakeSpeakerState, detail: str | None = None) -> None:
        self.state = state
        self.history.append(FakeSpeakerCommand(self.revision, state, self.latest_text, (detail or "")[:160] or None))


class FixtureSpeechToText(SpeechToTextPort):
    FIXTURES = {"one": "one", "four": "four", "letter_b": "B", "cat": "cat"}

    def status(self) -> dict[str, str | bool]:
        return {"backend": "fake_fixture", "available": True, "detail": "Deterministic local fixtures only"}

    def transcribe(self, audio_path: Path) -> Transcript:
        raise SpeechToTextError("Fake fixture STT never reads audio")

    def transcribe_fixture(self, fixture_id: str, transcript: str | None = None) -> Transcript:
        if transcript is not None:
            value = transcript
        else:
            try:
                value = self.FIXTURES[fixture_id]
            except KeyError as exc:
                raise SpeechToTextError("Unknown deterministic transcript fixture") from exc
        cleaned = _require_speech(value)
        if len(cleaned) > 100:
            raise SpeechToTextError("Injected transcript is too long")
        return Transcript(text=cleaned, backend="fake_fixture", processing_seconds=0.0)


class FakeMicrophoneState(StrEnum):
    IDLE = "idle"
    ARMED = "armed"
    LISTENING = "listening"
    PROCESSING = "processing"
    CANCELLED = "cancelled"
    ERROR = "error"


class FakeReachyMicrophone:
    def __init__(self, *, stt: SpeechToTextPort, speaker_active: Callable[[], bool], clock: Callable[[], float] = time.monotonic) -> None:
        self.stt = stt
        self.speaker_active = speaker_active
        self.clock = clock
        self.state = FakeMicrophoneState.IDLE
        self.pending_transcript: Transcript | None = None
        self.last_error: str | None = None
        self.started_at: float | None = None

    @property
    def active(self) -> bool:
        return self.state in {FakeMicrophoneState.ARMED, FakeMicrophoneState.LISTENING, FakeMicrophoneState.PROCESSING}

    def arm(self) -> None:
        if self.speaker_active():
            raise RuntimeError("Fake microphone cannot arm while speech is active")
        self.state = FakeMicrophoneState.ARMED
        self.pending_transcript = None
        self.last_error = None

    def start(self) -> None:
        if self.speaker_active():
            raise RuntimeError("Fake microphone cannot listen while speech is active")
        if self.state not in {FakeMicrophoneState.IDLE, FakeMicrophoneState.ARMED, FakeMicrophoneState.CANCELLED, FakeMicrophoneState.ERROR}:
            raise RuntimeError(f"Fake microphone cannot start while {self.state}")
        self.state = FakeMicrophoneState.LISTENING
        self.started_at = self.clock()
        self.pending_transcript = None

    def inject(self, *, fixture_id: str, transcript: str | None = None) -> Transcript:
        if self.state is not FakeMicrophoneState.LISTENING:
            raise RuntimeError("Fake microphone is not listening")
        if self.speaker_active():
            self.cancel()
            raise RuntimeError("Speech started before fake capture completed")
        self.state = FakeMicrophoneState.PROCESSING
        try:
            self.pending_transcript = self.stt.transcribe_fixture(fixture_id, transcript)
            return self.pending_transcript
        except SpeechToTextError as exc:
            self.state = FakeMicrophoneState.ERROR
            self.last_error = str(exc)[:160]
            raise

    def consume(self) -> Transcript | None:
        result = self.pending_transcript
        self.pending_transcript = None
        if self.state is FakeMicrophoneState.PROCESSING:
            self.state = FakeMicrophoneState.IDLE
        return result

    def cancel(self) -> None:
        if self.active:
            self.pending_transcript = None
            self.state = FakeMicrophoneState.CANCELLED

    def snapshot(self) -> dict[str, object]:
        return {"state": self.state.value, "active": self.active, "has_pending_transcript": self.pending_transcript is not None, "last_error": self.last_error}
