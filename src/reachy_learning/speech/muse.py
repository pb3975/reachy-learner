"""Meta Muse Voice Transcribe streaming provider.

Speaks the Meta Model API realtime ASR protocol (`wss://api.meta.ai/v1/asr/realtime`):
one JSON handshake frame carrying the bearer token, raw 16-bit mono PCM binary
frames at roughly real-time pace, a final `{"type": "endStream"}` frame, and
JSON events back (`speechStart`, `transcript`, `speechEnd`, `speechComplete`,
`speaker`, `error`). Everything is reduced to the normalized `SpeechEvent`
union before leaving this module; the API key is never stored on the
instance's public state, never logged, and scrubbed from error details.

This is a cloud provider: audio leaves the Pi. It is only constructed when the
owner selects `REACHY_BUDDY_SPEECH_PROVIDER=muse` and supplies a key.
"""
from __future__ import annotations

import json
import queue
import re
import threading
import time
from typing import Any, Callable
import uuid

from .events import FinalTranscript, PartialTranscript, SpeechEnded, SpeechError, SpeechStarted
from .provider import EventSink, SpeechProvider


DEFAULT_URL = "wss://api.meta.ai/v1/asr/realtime"
DEFAULT_MODEL = "muse-voice-transcribe-1.0"
MODES = {"push_to_talk": "PUSH_TO_TALK", "endpointing": "ENDPOINTING", "diarization": "DIARIZATION"}
ENCODINGS = {16_000: "PCM_16KHZ", 24_000: "PCM_24KHZ"}
MAX_QUEUED_CHUNKS = 512
MAX_TEXT = 320
MAX_DETAIL = 160
_CONTROL = re.compile(r"[\x00-\x1f\x7f<>]")
_SPEAKER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,31}$")

_END = object()

Connector = Callable[[str, float], Any]


def _default_connector(url: str, timeout: float) -> Any:
    from websockets.sync.client import connect

    return connect(url, open_timeout=timeout, close_timeout=timeout, max_size=1 << 20)


class MuseSpeechProvider(SpeechProvider):
    """One realtime Muse session per connect(); safe to call from any thread."""

    def __init__(
        self,
        *,
        api_key: str,
        url: str = DEFAULT_URL,
        mode: str = "endpointing",
        model: str = DEFAULT_MODEL,
        sample_rate: int = 16_000,
        connect_timeout: float = 10.0,
        connector: Connector | None = None,
    ) -> None:
        if not isinstance(api_key, str) or not api_key.strip() or any(char.isspace() for char in api_key):
            raise ValueError("Muse API key is required and cannot contain whitespace")
        if mode not in MODES:
            raise ValueError(f"Muse mode must be one of {sorted(MODES)}")
        if sample_rate not in ENCODINGS:
            raise ValueError("Muse sample rate must be 16000 or 24000")
        if not (url.startswith("wss://") or url.startswith("ws://127.0.0.1") or url.startswith("ws://localhost")):
            raise ValueError("Muse URL must be wss:// (or a loopback ws:// test server)")
        if not 1.0 <= float(connect_timeout) <= 30.0:
            raise ValueError("Muse connect timeout must be between 1 and 30 seconds")
        self._api_key = api_key
        self.url = url
        self.mode = mode
        self.model = model
        self.sample_rate = sample_rate
        self.connect_timeout = float(connect_timeout)
        self._connector = connector or _default_connector
        self._sink: EventSink | None = None
        self._socket: Any = None
        self._outbound: queue.Queue[Any] = queue.Queue(maxsize=MAX_QUEUED_CHUNKS)
        self._sender: threading.Thread | None = None
        self._receiver: threading.Thread | None = None
        self._lock = threading.Lock()
        self._sequence = 0
        self._speaker: str | None = None
        self._last_final: tuple[str | None, str] | None = None
        self._ended = False
        self._closed = False
        self.connected = False
        self.events_received = 0
        self.event_shapes: dict[str, list[str]] = {}
        self.chunks_sent = 0
        self.bytes_sent = 0
        self.last_error: str | None = None

    # ---- SpeechProvider ---------------------------------------------------
    @property
    def name(self) -> str:
        return "muse"

    def connect(self, on_event: EventSink, *, fixture_id: str | None = None) -> None:
        del fixture_id  # fixtures belong to the mock provider only
        session_id = f"rlb-{uuid.uuid4().hex[:16]}"
        separator = "&" if "?" in self.url else "?"
        socket = self._connector(f"{self.url}{separator}sessionId={session_id}", self.connect_timeout)
        handshake = {
            "authorization": {"accessToken": f"Bearer {self._api_key}"},
            "audioEncoding": ENCODINGS[self.sample_rate],
            "model": self.model,
            "mode": MODES[self.mode],
            "partialMode": "CUMULATIVE",
            "emitAudioProgress": False,
        }
        try:
            socket.send(json.dumps(handshake))
            acknowledgement = self._parse(socket.recv(timeout=self.connect_timeout))
        except Exception as exc:  # noqa: BLE001 - reduced to a bounded error below
            self._safe_close(socket)
            raise RuntimeError(self._scrub(f"Muse handshake failed: {exc}")) from exc
        if not isinstance(acknowledgement, dict) or "sessionId" not in acknowledgement or acknowledgement.get("type") == "error":
            self._safe_close(socket)
            detail = acknowledgement.get("message") if isinstance(acknowledgement, dict) else "unexpected handshake reply"
            raise RuntimeError(self._scrub(f"Muse rejected the session: {detail}"))
        self._sink = on_event
        self._socket = socket
        self.connected = True
        self._receiver = threading.Thread(target=self._receive_loop, name="muse-receiver", daemon=True)
        self._sender = threading.Thread(target=self._send_loop, name="muse-sender", daemon=True)
        self._receiver.start()
        self._sender.start()

    def send_audio(self, chunk: bytes) -> None:
        if not self.connected or self._closed:
            raise RuntimeError("Muse session is not connected")
        try:
            self._outbound.put(bytes(chunk), timeout=1.0)
        except queue.Full as exc:
            raise RuntimeError("Muse audio queue is full") from exc

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        if self.connected:
            try:
                self._outbound.put(_END, timeout=1.0)
            except queue.Full:
                pass
            if self._sender is not None:
                self._sender.join(timeout=3.0)
            if self._receiver is not None:
                self._receiver.join(timeout=5.0)
        self._safe_close(self._socket)
        self.connected = False

    def describe(self) -> dict[str, Any]:
        return {
            "provider": self.name,
            "mode": self.mode,
            "encoding": ENCODINGS[self.sample_rate],
            "connected": self.connected,
            "chunks_sent": self.chunks_sent,
            "events_received": self.events_received,
            "event_shapes": dict(sorted(self.event_shapes.items())),
            "last_error": self.last_error,
        }

    # ---- internals --------------------------------------------------------
    def _send_loop(self) -> None:
        socket = self._socket
        try:
            while True:
                item = self._outbound.get()
                if item is _END:
                    socket.send(json.dumps({"type": "endStream"}))
                    self._ended = True
                    return
                socket.send(item)
                self.chunks_sent += 1
                self.bytes_sent += len(item)
        except Exception as exc:  # noqa: BLE001
            self._emit_error(f"Muse audio send failed: {exc}")

    def _receive_loop(self) -> None:
        socket = self._socket
        try:
            while True:
                try:
                    raw = socket.recv(timeout=60.0)
                except TimeoutError:
                    if self._closed:
                        return
                    continue
                message = self._parse(raw)
                if isinstance(message, dict):
                    self.events_received += 1
                    self._dispatch(message)
        except Exception as exc:  # noqa: BLE001 - includes the normal server close
            closed_normally = self._ended or self._closed
            if not closed_normally:
                self._emit_error(f"Muse connection closed: {exc}")
        finally:
            self.connected = False

    def _dispatch(self, message: dict[str, Any]) -> None:
        kind = message.get("type")
        # Field names only (never values) so unexpected event shapes can be diagnosed.
        if len(self.event_shapes) < 32:
            self.event_shapes[str(kind)[:32]] = sorted(str(key)[:32] for key in message)[:16]
        if kind is None:
            return  # handshake acknowledgement
        if kind == "speaker":
            label = str(message.get("label") or "")
            self._speaker = label if _SPEAKER.fullmatch(label) else None
            return
        if kind == "speechStart":
            self._last_final = None
            self._emit(SpeechStarted(sequence=self._next(), speaker_id=self._speaker))
        elif kind == "transcript":
            text = self._text(message.get("transcript", message.get("text", "")))
            if message.get("final") is True:
                self._emit_final(text)
            else:
                self._emit(PartialTranscript(sequence=self._next(), text=text, speaker_id=self._speaker))
        elif kind == "speechComplete":
            self._emit_final(self._text(message.get("transcript", "")))
        elif kind == "speechEnd":
            self._emit(SpeechEnded(sequence=self._next(), speaker_id=self._speaker))
        elif kind == "error":
            self._emit_error(f"Muse error: {message.get('message', 'unknown')}")
        # audioProgress and unknown events are ignored on purpose.

    def _emit_final(self, text: str) -> None:
        if not text:
            return
        key = (self._speaker, text)
        if self._last_final == key:
            return
        self._last_final = key
        self._emit(FinalTranscript(sequence=self._next(), text=text, speaker_id=self._speaker))

    def _emit_error(self, detail: str) -> None:
        cleaned = self._scrub(detail)[:MAX_DETAIL]
        self.last_error = cleaned
        try:
            self._emit(SpeechError(sequence=self._next(), detail=cleaned or "Muse error", recoverable=False))
        except ValueError:
            self._emit(SpeechError(sequence=self._next(), detail="Muse error", recoverable=False))

    def _emit(self, event: Any) -> None:
        sink = self._sink
        if sink is not None:
            sink(event)

    def _next(self) -> int:
        with self._lock:
            self._sequence += 1
            return self._sequence

    def _text(self, value: Any) -> str:
        text = _CONTROL.sub("", str(value or "")).strip()
        return text[:MAX_TEXT].strip()

    def _scrub(self, detail: str) -> str:
        cleaned = detail.replace(self._api_key, "[redacted]")
        cleaned = re.sub(r"Bearer\s+\S+", "Bearer [redacted]", cleaned)
        cleaned = re.sub(r"https?://\S+|wss?://\S+", "[url]", cleaned)
        return _CONTROL.sub("", cleaned).strip()

    @staticmethod
    def _parse(raw: Any) -> Any:
        if isinstance(raw, (bytes, bytearray)):
            return None
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _safe_close(socket: Any) -> None:
        if socket is None:
            return
        try:
            socket.close()
        except Exception:  # noqa: BLE001
            pass


def create_muse_provider_factory(settings: Any) -> Callable[[], MuseSpeechProvider]:
    api_key = str(getattr(settings, "muse_api_key", ""))
    url = str(getattr(settings, "muse_url", DEFAULT_URL))
    mode = str(getattr(settings, "muse_mode", "endpointing"))
    # Validate once at startup so a missing key fails closed before any lesson.
    MuseSpeechProvider(api_key=api_key, url=url, mode=mode)
    return lambda: MuseSpeechProvider(api_key=api_key, url=url, mode=mode)


def wait_for(predicate: Callable[[], bool], timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()
