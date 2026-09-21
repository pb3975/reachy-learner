from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
import threading
from typing import Any, Callable


MAX_CLIP_SECONDS = 90.0
MAX_TTS_TEXT = 320


class TextToSpeechError(RuntimeError):
    pass


class AudioPlaybackError(RuntimeError):
    pass


class AudioCaptureError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class AudioClip:
    """Signed 16-bit little-endian PCM held in memory for one spoken event."""

    sample_rate: int
    channels: int
    pcm: bytes

    def __post_init__(self) -> None:
        if isinstance(self.sample_rate, bool) or not 8_000 <= self.sample_rate <= 48_000:
            raise ValueError("Audio clip sample rate must be between 8 kHz and 48 kHz")
        if self.channels not in (1, 2):
            raise ValueError("Audio clip must be mono or stereo")
        if not self.pcm or len(self.pcm) % (2 * self.channels):
            raise ValueError("Audio clip PCM must be whole 16-bit frames")
        if self.duration_seconds > MAX_CLIP_SECONDS:
            raise ValueError(f"Audio clip exceeds {MAX_CLIP_SECONDS:g} seconds")

    @property
    def frames(self) -> int:
        return len(self.pcm) // (2 * self.channels)

    @property
    def duration_seconds(self) -> float:
        return self.frames / self.sample_rate


class TextToSpeechPort(ABC):
    """Render bounded lesson text to PCM offline; never a cloud service."""

    @abstractmethod
    def synthesize(self, text: str) -> AudioClip:
        raise NotImplementedError

    @abstractmethod
    def describe(self) -> dict[str, Any]:
        """Non-secret engine/voice facts for diagnostics."""
        raise NotImplementedError

    def warm_up(self) -> None:
        """Load models ahead of the first lesson event; failures surface later."""


class AudioPlaybackPort(ABC):
    """Play exactly one clip at a time on the named Reachy output device."""

    @abstractmethod
    def play(self, clip: AudioClip, on_finished: Callable[[str | None], None]) -> None:
        """Start playback; call on_finished(None) at end of stream or on_finished(detail) on error."""
        raise NotImplementedError

    @abstractmethod
    def pause(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def resume(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def stop(self) -> None:
        """Stop immediately and release the device; must be idempotent."""
        raise NotImplementedError

    @abstractmethod
    def describe(self) -> dict[str, Any]:
        raise NotImplementedError

    def close(self) -> None:
        self.stop()


class AudioCapturePort(ABC):
    """Record bounded 16 kHz mono WAV from the named Reachy input device."""

    @abstractmethod
    def record(
        self,
        destination: Path,
        *,
        max_seconds: float,
        stop_event: threading.Event,
        cancel_event: threading.Event,
    ) -> None:
        """Block until max_seconds elapse or stop_event is set; abort on cancel_event."""
        raise NotImplementedError

    @abstractmethod
    def describe(self) -> dict[str, Any]:
        raise NotImplementedError

    def close(self) -> None:
        """Release any device handle."""


ChunkSink = Callable[[bytes], None]


class AudioStreamPort(ABC):
    """Deliver live 16 kHz mono S16LE chunks from the named Reachy input device."""

    @abstractmethod
    def stream(
        self,
        on_chunk: ChunkSink,
        *,
        max_seconds: float,
        stop_event: threading.Event,
        cancel_event: threading.Event,
        chunk_bytes: int = 2048,
    ) -> None:
        """Block, calling on_chunk at real-time pace, until max_seconds elapse or stop_event/cancel_event is set."""
        raise NotImplementedError

    @abstractmethod
    def describe(self) -> dict[str, Any]:
        raise NotImplementedError

    def close(self) -> None:
        """Release any device handle."""


class AudioTurnLock:
    """Exactly one of the speaker or the microphone may own Reachy's audio."""

    SPEAKER = "speaker"
    MICROPHONE = "microphone"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.owner: str | None = None

    def acquire(self, owner: str) -> bool:
        if owner not in {self.SPEAKER, self.MICROPHONE}:
            raise ValueError("Unknown audio turn owner")
        with self._lock:
            if self.owner is None or self.owner == owner:
                self.owner = owner
                return True
            return False

    def release(self, owner: str) -> None:
        with self._lock:
            if self.owner == owner:
                self.owner = None

    def held_by(self, owner: str) -> bool:
        with self._lock:
            return self.owner == owner

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {"owner": self.owner}
