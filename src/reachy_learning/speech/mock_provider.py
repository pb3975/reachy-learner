"""Deterministic, audio-free mock speech provider.

The mock ignores audio bytes entirely. Each fixture is a script of normalized
events keyed by the number of audio chunks received; events whose threshold
has not been reached by the time the session closes are flushed on `close()`.
This lets tests and the emulator exercise turn-taking, hesitation, spelling,
self-correction, and multi-speaker sequences without any microphone, model,
credential, or network access.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .events import FinalTranscript, PartialTranscript, SpeechEnded, SpeechError, SpeechEvent, SpeechStarted
from .provider import EventSink, SpeechProvider


@dataclass(frozen=True, slots=True)
class ScriptedEvent:
    after_chunks: int
    event: SpeechEvent


def _script(*steps: tuple[int, SpeechEvent]) -> tuple[ScriptedEvent, ...]:
    return tuple(ScriptedEvent(after_chunks=chunks, event=event) for chunks, event in steps)


CHILD = "child"
PARENT = "parent"

SCENARIOS: dict[str, tuple[ScriptedEvent, ...]] = {
    "four": _script(
        (1, SpeechStarted(sequence=1, speaker_id=CHILD)),
        (2, PartialTranscript(sequence=2, text="fo", speaker_id=CHILD)),
        (3, FinalTranscript(sequence=3, text="four", speaker_id=CHILD)),
        (4, SpeechEnded(sequence=4, speaker_id=CHILD)),
    ),
    "hesitation": _script(
        (1, SpeechStarted(sequence=1, speaker_id=CHILD)),
        (2, PartialTranscript(sequence=2, text="four", speaker_id=CHILD)),
        (3, PartialTranscript(sequence=3, text="four... um", speaker_id=CHILD)),
        (4, PartialTranscript(sequence=4, text="four... um... fi", speaker_id=CHILD)),
        (5, FinalTranscript(sequence=5, text="four... um... five", speaker_id=CHILD)),
        (6, SpeechEnded(sequence=6, speaker_id=CHILD)),
    ),
    "spelling_cat": _script(
        (1, SpeechStarted(sequence=1, speaker_id=CHILD)),
        (2, PartialTranscript(sequence=2, text="C", speaker_id=CHILD)),
        (3, PartialTranscript(sequence=3, text="C, A", speaker_id=CHILD)),
        (4, FinalTranscript(sequence=4, text="C, A, T", speaker_id=CHILD)),
        (5, SpeechEnded(sequence=5, speaker_id=CHILD)),
    ),
    "spelling_repeat": _script(
        (1, SpeechStarted(sequence=1, speaker_id=CHILD)),
        (2, PartialTranscript(sequence=2, text="D, D", speaker_id=CHILD)),
        (3, FinalTranscript(sequence=3, text="D, D, O, G", speaker_id=CHILD)),
        (4, SpeechEnded(sequence=4, speaker_id=CHILD)),
    ),
    "spelling_start_over": _script(
        (1, SpeechStarted(sequence=1, speaker_id=CHILD)),
        (2, PartialTranscript(sequence=2, text="B, A", speaker_id=CHILD)),
        (3, PartialTranscript(sequence=3, text="B, A, start over", speaker_id=CHILD)),
        (4, FinalTranscript(sequence=4, text="B, A, start over, S, U, N", speaker_id=CHILD)),
        (5, SpeechEnded(sequence=5, speaker_id=CHILD)),
    ),
    "self_correction": _script(
        (1, SpeechStarted(sequence=1, speaker_id=CHILD)),
        (2, PartialTranscript(sequence=2, text="three", speaker_id=CHILD)),
        (3, PartialTranscript(sequence=3, text="three, no wait", speaker_id=CHILD)),
        (4, FinalTranscript(sequence=4, text="three, no wait, four", speaker_id=CHILD)),
        (5, SpeechEnded(sequence=5, speaker_id=CHILD)),
    ),
    "parent_then_child": _script(
        (1, SpeechStarted(sequence=1, speaker_id=PARENT)),
        (2, PartialTranscript(sequence=2, text="say the number", speaker_id=PARENT)),
        (2, FinalTranscript(sequence=3, text="say the number you see", speaker_id=PARENT)),
        (3, SpeechEnded(sequence=4, speaker_id=PARENT)),
        (4, SpeechStarted(sequence=5, speaker_id=CHILD)),
        (5, PartialTranscript(sequence=6, text="fi", speaker_id=CHILD)),
        (6, FinalTranscript(sequence=7, text="five", speaker_id=CHILD)),
        (6, SpeechEnded(sequence=8, speaker_id=CHILD)),
    ),
    "final_before_end": _script(
        (1, SpeechStarted(sequence=1, speaker_id=CHILD)),
        (2, FinalTranscript(sequence=2, text="two", speaker_id=CHILD)),
        (4, SpeechEnded(sequence=3, speaker_id=CHILD)),
    ),
    "silence": _script(
        (1, SpeechStarted(sequence=1, speaker_id=CHILD)),
        (2, FinalTranscript(sequence=2, text="[BLANK_AUDIO]", speaker_id=CHILD)),
        (3, SpeechEnded(sequence=3, speaker_id=CHILD)),
    ),
    "recoverable_error": _script(
        (1, SpeechStarted(sequence=1, speaker_id=CHILD)),
        (2, SpeechError(sequence=2, detail="Brief network hiccup", recoverable=True)),
        (3, FinalTranscript(sequence=3, text="six", speaker_id=CHILD)),
        (4, SpeechEnded(sequence=4, speaker_id=CHILD)),
    ),
    "fatal_error": _script(
        (1, SpeechStarted(sequence=1, speaker_id=CHILD)),
        (2, SpeechError(sequence=2, detail="Speech service unavailable", recoverable=False)),
    ),
    "yes": _script(
        (1, SpeechStarted(sequence=1, speaker_id=CHILD)),
        (2, FinalTranscript(sequence=2, text="yes", speaker_id=CHILD)),
        (2, SpeechEnded(sequence=3, speaker_id=CHILD)),
    ),
    "no": _script(
        (1, SpeechStarted(sequence=1, speaker_id=CHILD)),
        (2, FinalTranscript(sequence=2, text="no", speaker_id=CHILD)),
        (2, SpeechEnded(sequence=3, speaker_id=CHILD)),
    ),
    "help_me": _script(
        (1, SpeechStarted(sequence=1, speaker_id=CHILD)),
        (2, FinalTranscript(sequence=2, text="I don't know", speaker_id=CHILD)),
        (2, SpeechEnded(sequence=3, speaker_id=CHILD)),
    ),
    "say_it_again": _script(
        (1, SpeechStarted(sequence=1, speaker_id=CHILD)),
        (2, FinalTranscript(sequence=2, text="say it again", speaker_id=CHILD)),
        (2, SpeechEnded(sequence=3, speaker_id=CHILD)),
    ),
    "mumble": _script(
        (1, SpeechStarted(sequence=1, speaker_id=CHILD)),
        (2, FinalTranscript(sequence=2, text="banana", speaker_id=CHILD)),
        (2, SpeechEnded(sequence=3, speaker_id=CHILD)),
    ),
    "letter_b": _script(
        (1, SpeechStarted(sequence=1, speaker_id=CHILD)),
        (2, FinalTranscript(sequence=2, text="um it's bee", speaker_id=CHILD)),
        (2, SpeechEnded(sequence=3, speaker_id=CHILD)),
    ),
    "letter_see": _script(
        (1, SpeechStarted(sequence=1, speaker_id=CHILD)),
        (2, FinalTranscript(sequence=2, text="see", speaker_id=CHILD)),
        (2, SpeechEnded(sequence=3, speaker_id=CHILD)),
    ),
    "letter_ay": _script(
        (1, SpeechStarted(sequence=1, speaker_id=CHILD)),
        (2, FinalTranscript(sequence=2, text="A", speaker_id=CHILD)),
        (2, SpeechEnded(sequence=3, speaker_id=CHILD)),
    ),
    "letter_tee": _script(
        (1, SpeechStarted(sequence=1, speaker_id=CHILD)),
        (2, FinalTranscript(sequence=2, text="tee", speaker_id=CHILD)),
        (2, SpeechEnded(sequence=3, speaker_id=CHILD)),
    ),
    "never_ends": _script(
        (1, SpeechStarted(sequence=1, speaker_id=CHILD)),
        (2, PartialTranscript(sequence=2, text="seven", speaker_id=CHILD)),
        (3, FinalTranscript(sequence=3, text="seven", speaker_id=CHILD)),
    ),
}

DEFAULT_SCENARIO = "four"
MAX_FIXTURE_ID = 40


class MockSpeechProvider(SpeechProvider):
    """Emits a scripted event sequence as audio chunks arrive; reads no audio."""

    def __init__(self, *, fail_connect: bool = False, fail_send: bool = False) -> None:
        self.fail_connect = fail_connect
        self.fail_send = fail_send
        self.fixture_id: str | None = None
        self.chunks_received = 0
        self.bytes_received = 0
        self.connected = False
        self.closed = False
        self._sink: EventSink | None = None
        self._pending: list[ScriptedEvent] = []
        self._emitted = 0

    @property
    def name(self) -> str:
        return "mock"

    def connect(self, on_event: EventSink, *, fixture_id: str | None = None) -> None:
        if self.fail_connect:
            raise RuntimeError("mock connect failure")
        fixture = fixture_id or DEFAULT_SCENARIO
        if len(fixture) > MAX_FIXTURE_ID or fixture not in SCENARIOS:
            raise ValueError("Unknown speech fixture")
        self.fixture_id = fixture
        self._sink = on_event
        self._pending = list(SCENARIOS[fixture])
        self.connected = True
        self.closed = False

    def send_audio(self, chunk: bytes) -> None:
        if not self.connected or self.closed:
            raise RuntimeError("mock provider is not connected")
        if self.fail_send:
            raise RuntimeError("mock send failure")
        self.chunks_received += 1
        self.bytes_received += len(chunk)
        self._emit_due(self.chunks_received)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        # A closing provider flushes whatever the script still holds so tests
        # that send few chunks still observe the whole sequence.
        self._emit_due(None)
        self.connected = False
        self._sink = None

    def describe(self) -> dict[str, Any]:
        return {
            "provider": self.name,
            "fixture_id": self.fixture_id,
            "chunks_received": self.chunks_received,
            "events_emitted": self._emitted,
            "connected": self.connected,
        }

    def _emit_due(self, chunks: int | None) -> None:
        sink = self._sink
        while self._pending and (chunks is None or self._pending[0].after_chunks <= chunks):
            scripted = self._pending.pop(0)
            self._emitted += 1
            if sink is not None:
                sink(scripted.event)
