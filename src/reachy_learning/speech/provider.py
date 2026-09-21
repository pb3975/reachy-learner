"""Provider-independent streaming speech boundary.

`SpeechProvider` is the only thing a concrete recognizer implements. The
`SpeechGateway` owns at most one `SpeechSession` at a time, holds the shared
audio-turn lock while the session is open, forwards only normalized
`SpeechEvent`s, and proposes a transcript for confirmation only after the
provider has reported both `speech_ended` and a `final_transcript` for the same
stretch of speech. Partial transcripts never reach the lesson engine, and the
gateway never scores anything.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass, field
from enum import StrEnum
import secrets
import threading
import time
from typing import Any, Callable

from reachy_learning.audio.ports import AudioTurnLock

from .events import (
    FinalTranscript,
    PartialTranscript,
    SpeechEnded,
    SpeechError,
    SpeechEvent,
    SpeechStarted,
    is_speech_event,
)
from .spelling import negation_only, normalize_for_confirmation
from .stt import Transcript, _require_speech


# One chunk is 64 ms of 16 kHz mono PCM; base64 plus the JSON envelope stays
# under the transport's 4096-byte WebSocket message cap.
MAX_AUDIO_CHUNK_BYTES = 2048
MAX_AUDIO_CHUNKS = 512
MAX_SESSION_SECONDS = 30.0
MAX_EVENT_BACKLOG = 64
MAX_HISTORY = 16
GATEWAY_BACKEND = "speech_gateway"

EventSink = Callable[[SpeechEvent], None]


class SpeechProviderError(RuntimeError):
    pass


class SpeechProvider(ABC):
    """One streaming recognizer connection. Implementations must be audio-agnostic to callers."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Short provider identifier for developer diagnostics only."""
        raise NotImplementedError

    @abstractmethod
    def connect(self, on_event: EventSink, *, fixture_id: str | None = None) -> None:
        """Open the provider link; events are delivered through `on_event`."""
        raise NotImplementedError

    @abstractmethod
    def send_audio(self, chunk: bytes) -> None:
        raise NotImplementedError

    @abstractmethod
    def close(self) -> None:
        """Flush and release the link; must be idempotent."""
        raise NotImplementedError

    def describe(self) -> dict[str, Any]:
        return {"provider": self.name}


class SpeechSessionState(StrEnum):
    OPEN = "open"
    LISTENING = "listening"
    ENDED = "ended"
    PROPOSED = "proposed"
    CLOSED = "closed"
    CANCELLED = "cancelled"
    ERROR = "error"


ACTIVE_SESSION_STATES = {SpeechSessionState.OPEN, SpeechSessionState.LISTENING, SpeechSessionState.ENDED}


@dataclass(slots=True)
class SpeechSession:
    session_id: str
    opened_at: float
    state: SpeechSessionState = SpeechSessionState.OPEN
    chunks: int = 0
    audio_bytes: int = 0
    events: int = 0
    partials: int = 0
    speech_segments: int = 0
    last_error: str | None = None
    speech_ended_at_sequence: int | None = None
    final_after_end: FinalTranscript | None = None
    pending_final: FinalTranscript | None = None
    proposed: Transcript | None = None
    backlog: deque[SpeechEvent] = field(default_factory=lambda: deque(maxlen=MAX_EVENT_BACKLOG))

    @property
    def active(self) -> bool:
        return self.state in ACTIVE_SESSION_STATES

    def public_dict(self) -> dict[str, Any]:
        """Child-facing state: never provider names or transcript text."""
        return {
            "session_id": self.session_id,
            "state": self.state.value,
            "chunks": self.chunks,
            "speech_segments": self.speech_segments,
            "has_proposal": self.proposed is not None,
            "last_error": self.last_error,
        }


class SpeechGateway:
    """Owns one streaming session at a time and emits only normalized events."""

    def __init__(
        self,
        provider_factory: Callable[[], SpeechProvider],
        *,
        turn_lock: AudioTurnLock,
        input_gated: Callable[[], bool],
        capture_busy: Callable[[], bool] = lambda: False,
        clock: Callable[[], float] = time.monotonic,
        max_chunk_bytes: int = MAX_AUDIO_CHUNK_BYTES,
        max_chunks: int = MAX_AUDIO_CHUNKS,
        max_session_seconds: float = MAX_SESSION_SECONDS,
    ) -> None:
        if not 1 <= max_chunk_bytes <= MAX_AUDIO_CHUNK_BYTES:
            raise ValueError(f"max_chunk_bytes must be 1-{MAX_AUDIO_CHUNK_BYTES}")
        if not 1 <= max_chunks <= MAX_AUDIO_CHUNKS:
            raise ValueError(f"max_chunks must be 1-{MAX_AUDIO_CHUNKS}")
        if not 1.0 <= max_session_seconds <= MAX_SESSION_SECONDS:
            raise ValueError(f"max_session_seconds must be 1-{MAX_SESSION_SECONDS:g}")
        self._provider_factory = provider_factory
        self.turn_lock = turn_lock
        self.input_gated = input_gated
        self.capture_busy = capture_busy
        self.clock = clock
        self.max_chunk_bytes = max_chunk_bytes
        self.max_chunks = max_chunks
        self.max_session_seconds = max_session_seconds
        self._lock = threading.RLock()
        self._provider: SpeechProvider | None = None
        self._session: SpeechSession | None = None
        self._last_provider_name: str | None = None
        self._last_provider_description: dict[str, Any] | None = None
        self.sessions_opened = 0
        self.history: deque[dict[str, Any]] = deque(maxlen=MAX_HISTORY)

    # ---- session lifecycle -------------------------------------------------
    @property
    def session(self) -> SpeechSession | None:
        return self._session

    @property
    def active(self) -> bool:
        with self._lock:
            self._expire()
            return self._session is not None and self._session.active

    def open_session(self, *, fixture_id: str | None = None) -> SpeechSession:
        with self._lock:
            self._expire()
            if self.input_gated():
                raise RuntimeError("Speech input is gated while Reachy speaks")
            if self._session is not None and self._session.active:
                raise RuntimeError("A speech session is already open")
            if self.capture_busy():
                raise RuntimeError("Reachy audio is busy: the microphone is already listening")
            if not self.turn_lock.acquire(AudioTurnLock.MICROPHONE):
                raise RuntimeError("Reachy audio is busy")
            session = SpeechSession(session_id=f"speech-{secrets.token_hex(6)}", opened_at=self.clock())
            provider = self._provider_factory()
            try:
                provider.connect(lambda event: self._on_event(session, event), fixture_id=fixture_id)
            except Exception as exc:  # noqa: BLE001 - provider failures are bounded diagnostics
                self.turn_lock.release(AudioTurnLock.MICROPHONE)
                session.state = SpeechSessionState.ERROR
                session.last_error = "Speech service could not start"[:160]
                self._remember(session)
                raise RuntimeError("Speech service could not start") from exc
            self._provider = provider
            self._last_provider_name = provider.name
            self._session = session
            self.sessions_opened += 1
            return session

    def send_audio(self, session_id: str, chunk: bytes) -> SpeechSession:
        with self._lock:
            session = self._require(session_id)
            self._expire()
            if not session.active:
                raise RuntimeError(f"Speech session is {session.state.value}")
            if self.input_gated():
                self._finish(session, SpeechSessionState.CANCELLED, "Speech paused while Reachy speaks")
                raise RuntimeError("Speech input is gated while Reachy speaks")
            if not isinstance(chunk, (bytes, bytearray)) or not chunk:
                raise ValueError("Audio chunk must be non-empty bytes")
            if len(chunk) > self.max_chunk_bytes:
                raise ValueError(f"Audio chunk exceeds {self.max_chunk_bytes} bytes")
            if session.chunks >= self.max_chunks:
                self._finish(session, SpeechSessionState.ERROR, "Audio chunk limit reached")
                raise ValueError("Audio chunk limit reached")
            session.chunks += 1
            session.audio_bytes += len(chunk)
            provider = self._provider
            assert provider is not None
            try:
                provider.send_audio(bytes(chunk))
            except Exception as exc:  # noqa: BLE001
                self._finish(session, SpeechSessionState.ERROR, f"Speech service failed: {str(exc)[:100]}")
                raise RuntimeError("Speech service failed") from exc
            return session

    def end_audio(self, session_id: str) -> SpeechSession:
        """The client stopped talking; let the provider flush its final events."""
        with self._lock:
            session = self._require(session_id)
            if not session.active:
                return session
            self._close_provider()
            if session.active:
                target = SpeechSessionState.PROPOSED if session.proposed is not None else SpeechSessionState.CLOSED
                self._finish(session, target, None, release_provider=False)
            return session

    def cancel(self) -> None:
        """Abort any open session and discard a pending proposal; never scores."""
        with self._lock:
            session = self._session
            if session is None:
                return
            if session.active:
                self._finish(session, SpeechSessionState.CANCELLED, "Speech session cancelled")
            session.proposed = None
            if session.state is SpeechSessionState.PROPOSED:
                session.state = SpeechSessionState.CLOSED

    def close_session(self, session_id: str) -> SpeechSession:
        with self._lock:
            session = self._require(session_id)
            if session.active:
                self._finish(session, SpeechSessionState.CLOSED, None)
            return session

    def drain_events(self, session_id: str) -> list[dict[str, Any]]:
        with self._lock:
            session = self._require(session_id)
            self._expire()
            events = [event.public_dict() for event in session.backlog]
            session.backlog.clear()
            return events

    def consume_proposal(self) -> Transcript | None:
        with self._lock:
            session = self._session
            if session is None or session.proposed is None:
                return None
            if self.input_gated():
                session.proposed = None
                return None
            transcript, session.proposed = session.proposed, None
            if session.state is SpeechSessionState.PROPOSED:
                session.state = SpeechSessionState.CLOSED
            return transcript

    # ---- diagnostics ---------------------------------------------------------
    def public_state(self) -> dict[str, Any]:
        """Learner-facing state without provider identity."""
        with self._lock:
            self._expire()
            session = self._session
            return {
                "active": session is not None and session.active,
                "session": session.public_dict() if session else None,
                "has_proposal": session is not None and session.proposed is not None,
            }

    def snapshot(self) -> dict[str, Any]:
        """Developer diagnostics; the only place a provider name appears."""
        with self._lock:
            self._expire()
            session = self._session
            provider = self._provider
            return {
                "provider": provider.describe() if provider else self._last_provider_description,
                "session": self._session_diagnostics(session) if session else None,
                "sessions_opened": self.sessions_opened,
                "limits": {
                    "max_chunk_bytes": self.max_chunk_bytes,
                    "max_chunks": self.max_chunks,
                    "max_session_seconds": self.max_session_seconds,
                },
                "audio_turn": self.turn_lock.snapshot(),
                "history": list(self.history),
            }

    # ---- internals -----------------------------------------------------------
    def _require(self, session_id: str) -> SpeechSession:
        session = self._session
        if session is None or session.session_id != session_id:
            raise RuntimeError("Unknown speech session")
        return session

    def _on_event(self, session: SpeechSession, event: SpeechEvent) -> None:
        if not is_speech_event(event):
            raise SpeechProviderError("Provider emitted a non-normalized event")
        with self._lock:
            if self._session is not session or not session.active:
                return
            session.events += 1
            session.backlog.append(event)
            if isinstance(event, SpeechStarted):
                session.state = SpeechSessionState.LISTENING
                session.speech_segments += 1
                session.pending_final = None
                session.speech_ended_at_sequence = None
            elif isinstance(event, PartialTranscript):
                session.partials += 1
            elif isinstance(event, FinalTranscript):
                session.pending_final = event
                if session.speech_ended_at_sequence is not None:
                    self._propose(session, event)
            elif isinstance(event, SpeechEnded):
                session.speech_ended_at_sequence = event.sequence
                session.state = SpeechSessionState.ENDED
                if session.pending_final is not None:
                    self._propose(session, session.pending_final)
            elif isinstance(event, SpeechError):
                if event.recoverable:
                    session.last_error = event.detail
                else:
                    self._finish(session, SpeechSessionState.ERROR, event.detail)

    def _propose(self, session: SpeechSession, final: FinalTranscript) -> None:
        """Both speech_ended and final_transcript arrived: prepare confirmation text."""
        normalized = normalize_for_confirmation(final.text) or negation_only(final.text)
        try:
            cleaned = _require_speech(normalized)
        except Exception:  # noqa: BLE001 - silence/captions never become a proposal
            session.last_error = "No speech was detected. Please try again."
            session.pending_final = None
            return
        session.proposed = Transcript(
            text=cleaned[:100],
            backend=GATEWAY_BACKEND,
            processing_seconds=round(max(0.0, self.clock() - session.opened_at), 3),
        )
        session.final_after_end = final
        session.pending_final = None

    def _finish(
        self,
        session: SpeechSession,
        state: SpeechSessionState,
        detail: str | None,
        *,
        release_provider: bool = True,
    ) -> None:
        if release_provider:
            self._close_provider()
        session.state = state
        if detail:
            session.last_error = detail[:160]
        if state in {SpeechSessionState.CANCELLED, SpeechSessionState.ERROR}:
            session.proposed = None
        self.turn_lock.release(AudioTurnLock.MICROPHONE)
        self._remember(session)

    def _close_provider(self) -> None:
        provider, self._provider = self._provider, None
        if provider is None:
            return
        try:
            provider.close()
        except Exception:  # noqa: BLE001 - closing must never raise into the lesson thread
            pass
        try:
            self._last_provider_description = provider.describe()
        except Exception:  # noqa: BLE001
            self._last_provider_description = {"provider": self._last_provider_name}

    def _expire(self) -> None:
        session = self._session
        if session is None or not session.active:
            return
        if self.clock() - session.opened_at > self.max_session_seconds:
            self._finish(session, SpeechSessionState.ERROR, "Speech session timed out")

    @staticmethod
    def _session_diagnostics(session: SpeechSession) -> dict[str, Any]:
        return {
            **session.public_dict(),
            "audio_bytes": session.audio_bytes,
            "events": session.events,
            "partials": session.partials,
            "proposed_text_length": len(session.proposed.text) if session.proposed else 0,
        }

    def _remember(self, session: SpeechSession) -> None:
        self.history.append(
            {
                "session_id": session.session_id,
                "state": session.state.value,
                "chunks": session.chunks,
                "events": session.events,
                "partials": session.partials,
                "speech_segments": session.speech_segments,
                "proposed": session.proposed is not None or session.final_after_end is not None,
                "last_error": session.last_error,
            }
        )
