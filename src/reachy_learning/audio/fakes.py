from __future__ import annotations

from collections import deque
import math
from pathlib import Path
import struct
import threading
import time
from typing import Any, Callable
import wave

from .ports import (
    AudioCaptureError,
    AudioCapturePort,
    AudioClip,
    AudioPlaybackError,
    AudioPlaybackPort,
    AudioStreamPort,
    ChunkSink,
    TextToSpeechError,
    TextToSpeechPort,
)


class FakeTextToSpeech(TextToSpeechPort):
    """Deterministic offline stand-in: silence sized by word count, exact text log."""

    def __init__(self, *, seconds_per_word: float = 0.05, fail: bool = False) -> None:
        self.seconds_per_word = seconds_per_word
        self.fail = fail
        self.texts: list[str] = []

    def synthesize(self, text: str) -> AudioClip:
        self.texts.append(text)
        if self.fail:
            raise TextToSpeechError("fake synthesis failure")
        words = max(1, len(text.split()))
        frames = max(160, int(words * self.seconds_per_word * 16_000))
        return AudioClip(sample_rate=16_000, channels=1, pcm=bytes(frames * 2))

    def describe(self) -> dict[str, Any]:
        return {"engine": "fake", "voice": "silent-fixture"}


class FakeAudioPlayback(AudioPlaybackPort):
    """Records playback commands; completion is explicit or automatic."""

    def __init__(self, *, auto_complete: bool = True, fail_on_play: bool = False) -> None:
        self.auto_complete = auto_complete
        self.fail_on_play = fail_on_play
        self.commands: deque[str] = deque(maxlen=64)
        self.clips: list[AudioClip] = []
        self.state = "idle"
        self._on_finished: Callable[[str | None], None] | None = None
        self._lock = threading.Lock()

    def play(self, clip: AudioClip, on_finished: Callable[[str | None], None]) -> None:
        with self._lock:
            if self.state in {"playing", "paused"}:
                raise AudioPlaybackError("fake playback is busy")
            self.clips.append(clip)
            self.commands.append("play")
            self.state = "playing"
            self._on_finished = on_finished
        if self.fail_on_play:
            self.fail("fake playback failure")
        elif self.auto_complete:
            self.finish()

    def finish(self) -> None:
        with self._lock:
            if self.state != "playing":
                return
            callback, self._on_finished = self._on_finished, None
            self.state = "idle"
            self.commands.append("finished")
        if callback:
            callback(None)

    def fail(self, detail: str) -> None:
        with self._lock:
            callback, self._on_finished = self._on_finished, None
            self.state = "idle"
            self.commands.append("failed")
        if callback:
            callback(detail)

    def pause(self) -> None:
        with self._lock:
            if self.state == "playing":
                self.state = "paused"
                self.commands.append("pause")

    def resume(self) -> None:
        with self._lock:
            if self.state == "paused":
                self.state = "playing"
                self.commands.append("resume")

    def stop(self) -> None:
        with self._lock:
            if self.state != "idle":
                self.commands.append("stop")
            self.state = "idle"
            self._on_finished = None

    def describe(self) -> dict[str, Any]:
        return {"backend": "fake", "device": "fake-speaker"}


class FakeAudioCapture(AudioCapturePort):
    """Writes an audible synthetic 16 kHz mono WAV or waits for an explicit stop."""

    def __init__(self, *, seconds: float = 0.5, wait_for_stop: bool = False, fail: bool = False, silent: bool = False) -> None:
        self.seconds = seconds
        self.wait_for_stop = wait_for_stop
        self.fail = fail
        self.silent = silent
        self.recordings = 0
        self.cancelled = 0

    def record(
        self,
        destination: Path,
        *,
        max_seconds: float,
        stop_event: threading.Event,
        cancel_event: threading.Event,
    ) -> None:
        self.recordings += 1
        if self.fail:
            raise AudioCaptureError("fake capture failure")
        if self.wait_for_stop:
            while not stop_event.wait(0.01):
                if cancel_event.is_set():
                    self.cancelled += 1
                    raise AudioCaptureError("capture cancelled")
        if cancel_event.is_set():
            self.cancelled += 1
            raise AudioCaptureError("capture cancelled")
        frames = int(min(self.seconds, max_seconds) * 16_000)
        tone = bytes(frames * 2) if self.silent else b"".join(
            struct.pack("<h", int(6_000 * math.sin(2 * math.pi * 440 * index / 16_000)))
            for index in range(frames)
        )
        with wave.open(str(destination), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(16_000)
            audio.writeframes(tone)

    def describe(self) -> dict[str, Any]:
        return {"backend": "fake", "device": "fake-microphone"}


class FakeAudioStream(AudioStreamPort):
    """Replays a tone or digital silence as live 16 kHz chunks; optional real-time pacing."""

    def __init__(
        self,
        *,
        seconds: float = 1.0,
        silent: bool = False,
        realtime: bool = False,
        fail: bool = False,
        hold_after: bool = False,
    ) -> None:
        self.seconds = seconds
        self.silent = silent
        self.realtime = realtime
        self.fail = fail
        self.hold_after = hold_after
        self.streams = 0
        self.cancelled = 0
        self.chunks_delivered = 0

    def stream(
        self,
        on_chunk: ChunkSink,
        *,
        max_seconds: float,
        stop_event: threading.Event,
        cancel_event: threading.Event,
        chunk_bytes: int = 2048,
    ) -> None:
        self.streams += 1
        if self.fail:
            raise AudioCaptureError("fake stream failure")
        total_frames = int(min(self.seconds, max_seconds) * 16_000)
        frames_per_chunk = max(1, chunk_bytes // 2)
        produced = 0
        started = time.monotonic()
        while produced < total_frames:
            if cancel_event.is_set():
                self.cancelled += 1
                raise AudioCaptureError("capture cancelled")
            if stop_event.is_set():
                return
            count = min(frames_per_chunk, total_frames - produced)
            if self.silent:
                chunk = bytes(count * 2)
            else:
                chunk = b"".join(
                    struct.pack("<h", int(6_000 * math.sin(2 * math.pi * 440 * (produced + index) / 16_000)))
                    for index in range(count)
                )
            on_chunk(chunk)
            self.chunks_delivered += 1
            produced += count
            if self.realtime:
                target = started + produced / 16_000
                delay = target - time.monotonic()
                if delay > 0:
                    time.sleep(min(delay, 0.2))
        deadline = started + max_seconds
        while self.hold_after and time.monotonic() < deadline and not stop_event.is_set():
            if cancel_event.is_set():
                self.cancelled += 1
                raise AudioCaptureError("capture cancelled")
            time.sleep(0.01)

    def describe(self) -> dict[str, Any]:
        return {"backend": "fake", "device": "fake-microphone-stream"}
