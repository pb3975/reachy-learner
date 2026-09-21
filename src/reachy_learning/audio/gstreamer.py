from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import threading
import time
from typing import Any, Callable

from .ports import (
    AudioCaptureError,
    AudioCapturePort,
    AudioClip,
    AudioPlaybackError,
    AudioPlaybackPort,
    AudioStreamPort,
    ChunkSink,
)


DEFAULT_DEVICE_DESCRIPTION = "Reachy Mini Audio"
# A pipeline that has not reached PLAYING within this bound is treated as a
# failed speaker rather than waited on for the whole clip duration.
DEFAULT_START_TIMEOUT_SECONDS = 2.0
MAX_DETAIL = 160


def find_pulse_device(kind: str, description: str = DEFAULT_DEVICE_DESCRIPTION) -> str:
    """Resolve the PipeWire/PulseAudio node name for the named Reachy card.

    Selection is by human description, never by card index or serial-bearing
    node name, and monitor sources are excluded so the camera's capture device
    and loopbacks cannot be chosen by accident.
    """
    if kind not in {"sink", "source"}:
        raise ValueError("Audio device kind must be sink or source")
    pactl = shutil.which("pactl")
    if pactl is None:
        raise AudioPlaybackError("pactl is required to resolve the Reachy audio device")
    try:
        result = subprocess.run(
            [pactl, "-f", "json", "list", f"{kind}s"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise AudioPlaybackError("Could not query audio devices") from exc
    if result.returncode != 0:
        raise AudioPlaybackError("Audio server is not reachable for this user session")
    try:
        entries = json.loads(result.stdout or "[]")
    except json.JSONDecodeError as exc:
        raise AudioPlaybackError("Audio device listing was not valid JSON") from exc
    matches = [
        str(entry.get("name"))
        for entry in entries
        if isinstance(entry, dict)
        and description.casefold() in str(entry.get("description", "")).casefold()
        and "monitor" not in str(entry.get("name", "")).casefold()
    ]
    if len(matches) != 1:
        raise AudioPlaybackError(
            f"Expected exactly one {kind} matching '{description}'; found {len(matches)}"
        )
    return matches[0]


def _gst() -> Any:
    try:
        import gi

        gi.require_version("Gst", "1.0")
        from gi.repository import Gst
    except (ImportError, ValueError) as exc:  # pragma: no cover - hardware only
        raise AudioPlaybackError("GStreamer Python bindings are not installed") from exc
    if not Gst.is_initialized():
        Gst.init(None)
    return Gst


class GStreamerPlayback(AudioPlaybackPort):
    """One bounded `appsrc → pulsesink` pipeline per clip with pause/resume."""

    def __init__(
        self,
        *,
        device_description: str = DEFAULT_DEVICE_DESCRIPTION,
        start_timeout_seconds: float = DEFAULT_START_TIMEOUT_SECONDS,
    ) -> None:
        if not 0.1 <= float(start_timeout_seconds) <= 10.0:
            raise ValueError("start_timeout_seconds must be between 0.1 and 10 seconds")
        self.device_description = device_description
        self.start_timeout_seconds = float(start_timeout_seconds)
        self.device_name: str | None = None
        self._lock = threading.Lock()
        self._pipeline: Any = None
        self._watcher: threading.Thread | None = None
        self._generation = 0
        self.last_detail: str | None = None

    def _resolve(self) -> str:
        if self.device_name is None:
            self.device_name = find_pulse_device("sink", self.device_description)
        return self.device_name

    def play(self, clip: AudioClip, on_finished: Callable[[str | None], None]) -> None:
        Gst = _gst()
        device = self._resolve()
        with self._lock:
            if self._pipeline is not None:
                raise AudioPlaybackError("playback is busy")
            self._generation += 1
            generation = self._generation
            pipeline = Gst.Pipeline.new("reachy-learning-playback")
            source = Gst.ElementFactory.make("appsrc", "source")
            convert = Gst.ElementFactory.make("audioconvert", "convert")
            resample = Gst.ElementFactory.make("audioresample", "resample")
            sink = Gst.ElementFactory.make("pulsesink", "sink")
            if None in (source, convert, resample, sink):
                raise AudioPlaybackError("GStreamer audio elements are missing")
            caps = Gst.Caps.from_string(
                f"audio/x-raw,format=S16LE,layout=interleaved,rate={clip.sample_rate},channels={clip.channels}"
            )
            source.set_property("caps", caps)
            source.set_property("format", Gst.Format.TIME)
            source.set_property("block", True)
            sink.set_property("device", device)
            sink.set_property("client-name", "reachy-learning-buddy")
            for element in (source, convert, resample, sink):
                pipeline.add(element)
            if not (source.link(convert) and convert.link(resample) and resample.link(sink)):
                raise AudioPlaybackError("Could not link the playback pipeline")
            buffer = Gst.Buffer.new_wrapped(clip.pcm)
            buffer.pts = 0
            buffer.duration = int(clip.duration_seconds * Gst.SECOND)
            self._pipeline = pipeline
            if pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
                self._pipeline = None
                pipeline.set_state(Gst.State.NULL)
                raise AudioPlaybackError("Could not start playback on the Reachy speaker")
            source.emit("push-buffer", buffer)
            source.emit("end-of-stream")
            deadline = clip.duration_seconds + 5.0

        start_timeout = self.start_timeout_seconds

        def watch() -> None:
            bus = pipeline.get_bus()
            detail: str | None = None
            started = time.monotonic()
            reached_playing = False
            while True:
                message = bus.timed_pop_filtered(
                    100 * Gst.MSECOND,
                    Gst.MessageType.EOS | Gst.MessageType.ERROR,
                )
                with self._lock:
                    if self._generation != generation or self._pipeline is not pipeline:
                        return
                if message is not None:
                    if message.type == Gst.MessageType.ERROR:
                        error, _ = message.parse_error()
                        detail = f"Speaker playback error: {str(error.message)[:120]}"
                    elif not reached_playing:
                        _, state, _ = pipeline.get_state(0)
                        reached_playing = state == Gst.State.PLAYING
                        if not reached_playing:
                            detail = "Speaker finished without ever playing"
                    break
                _, state, _ = pipeline.get_state(0)
                paused = state == Gst.State.PAUSED
                if state == Gst.State.PLAYING:
                    reached_playing = True
                elapsed = time.monotonic() - started
                if not reached_playing and not paused and elapsed > start_timeout:
                    detail = f"Speaker did not start within {start_timeout:g} s"
                    break
                if not paused and elapsed > deadline:
                    detail = "Speaker playback timed out"
                    break
                if paused:
                    started = time.monotonic()
            with self._lock:
                if self._pipeline is pipeline:
                    pipeline.set_state(Gst.State.NULL)
                    self._pipeline = None
                self.last_detail = detail[:MAX_DETAIL] if detail else None
            on_finished(detail[:MAX_DETAIL] if detail else None)

        self._watcher = threading.Thread(target=watch, name="reachy-playback", daemon=True)
        self._watcher.start()

    def pause(self) -> None:
        Gst = _gst()
        with self._lock:
            if self._pipeline is not None:
                self._pipeline.set_state(Gst.State.PAUSED)

    def resume(self) -> None:
        Gst = _gst()
        with self._lock:
            if self._pipeline is not None:
                self._pipeline.set_state(Gst.State.PLAYING)

    def stop(self) -> None:
        with self._lock:
            pipeline, self._pipeline = self._pipeline, None
            self._generation += 1
        if pipeline is not None:
            Gst = _gst()
            pipeline.set_state(Gst.State.NULL)

    def describe(self) -> dict[str, Any]:
        return {
            "backend": "gstreamer-pulse",
            "device_description": self.device_description,
            "resolved": self.device_name is not None,
            "active": self._pipeline is not None,
            "start_timeout_seconds": self.start_timeout_seconds,
            "last_detail": self.last_detail,
        }


class GStreamerCapture(AudioCapturePort):
    """Bounded `pulsesrc → wavenc` capture normalized to 16 kHz mono."""

    def __init__(self, *, device_description: str = DEFAULT_DEVICE_DESCRIPTION) -> None:
        self.device_description = device_description
        self.device_name: str | None = None

    def _resolve(self) -> str:
        if self.device_name is None:
            self.device_name = find_pulse_device("source", self.device_description)
        return self.device_name

    def record(
        self,
        destination: Path,
        *,
        max_seconds: float,
        stop_event: threading.Event,
        cancel_event: threading.Event,
    ) -> None:
        Gst = _gst()
        try:
            device = self._resolve()
        except AudioPlaybackError as exc:
            raise AudioCaptureError(str(exc)) from exc
        pipeline = Gst.Pipeline.new("reachy-learning-capture")
        source = Gst.ElementFactory.make("pulsesrc", "source")
        convert = Gst.ElementFactory.make("audioconvert", "convert")
        resample = Gst.ElementFactory.make("audioresample", "resample")
        capsfilter = Gst.ElementFactory.make("capsfilter", "caps")
        encoder = Gst.ElementFactory.make("wavenc", "encoder")
        sink = Gst.ElementFactory.make("filesink", "sink")
        if None in (source, convert, resample, capsfilter, encoder, sink):
            raise AudioCaptureError("GStreamer capture elements are missing")
        source.set_property("device", device)
        source.set_property("client-name", "reachy-learning-buddy")
        capsfilter.set_property(
            "caps", Gst.Caps.from_string("audio/x-raw,format=S16LE,rate=16000,channels=1")
        )
        sink.set_property("location", str(destination))
        for element in (source, convert, resample, capsfilter, encoder, sink):
            pipeline.add(element)
        if not (
            source.link(convert)
            and convert.link(resample)
            and resample.link(capsfilter)
            and capsfilter.link(encoder)
            and encoder.link(sink)
        ):
            raise AudioCaptureError("Could not link the capture pipeline")
        bus = pipeline.get_bus()
        try:
            if pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
                raise AudioCaptureError("Could not open the Reachy microphone")
            deadline = time.monotonic() + max_seconds
            while time.monotonic() < deadline and not stop_event.is_set():
                if cancel_event.is_set():
                    raise AudioCaptureError("capture cancelled")
                message = bus.timed_pop_filtered(50 * Gst.MSECOND, Gst.MessageType.ERROR)
                if message is not None:
                    error, _ = message.parse_error()
                    raise AudioCaptureError(f"Microphone error: {str(error.message)[:120]}")
            pipeline.send_event(Gst.Event.new_eos())
            message = bus.timed_pop_filtered(
                3 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR
            )
            if message is None or message.type == Gst.MessageType.ERROR:
                raise AudioCaptureError("Microphone capture did not finish cleanly")
            if cancel_event.is_set():
                raise AudioCaptureError("capture cancelled")
        finally:
            pipeline.set_state(Gst.State.NULL)

    def describe(self) -> dict[str, Any]:
        return {
            "backend": "gstreamer-pulse",
            "device_description": self.device_description,
            "resolved": self.device_name is not None,
        }


class GStreamerStream(AudioStreamPort):
    """Live `pulsesrc → appsink` chunks normalized to 16 kHz mono S16LE."""

    def __init__(self, *, device_description: str = DEFAULT_DEVICE_DESCRIPTION) -> None:
        self.device_description = device_description
        self.device_name: str | None = None
        self.streams = 0

    def _resolve(self) -> str:
        if self.device_name is None:
            self.device_name = find_pulse_device("source", self.device_description)
        return self.device_name

    def stream(
        self,
        on_chunk: ChunkSink,
        *,
        max_seconds: float,
        stop_event: threading.Event,
        cancel_event: threading.Event,
        chunk_bytes: int = 2048,
    ) -> None:
        if not 256 <= chunk_bytes <= 8192 or chunk_bytes % 2:
            raise AudioCaptureError("Stream chunk size must be an even number of bytes between 256 and 8192")
        Gst = _gst()
        try:
            device = self._resolve()
        except AudioPlaybackError as exc:
            raise AudioCaptureError(str(exc)) from exc
        self.streams += 1
        pipeline = Gst.Pipeline.new("reachy-learning-stream")
        source = Gst.ElementFactory.make("pulsesrc", "source")
        convert = Gst.ElementFactory.make("audioconvert", "convert")
        resample = Gst.ElementFactory.make("audioresample", "resample")
        capsfilter = Gst.ElementFactory.make("capsfilter", "caps")
        sink = Gst.ElementFactory.make("appsink", "sink")
        if None in (source, convert, resample, capsfilter, sink):
            raise AudioCaptureError("GStreamer stream elements are missing")
        source.set_property("device", device)
        source.set_property("client-name", "reachy-learning-buddy")
        capsfilter.set_property(
            "caps", Gst.Caps.from_string("audio/x-raw,format=S16LE,rate=16000,channels=1,layout=interleaved")
        )
        sink.set_property("emit-signals", False)
        sink.set_property("sync", False)
        sink.set_property("max-buffers", 64)
        sink.set_property("drop", False)
        for element in (source, convert, resample, capsfilter, sink):
            pipeline.add(element)
        if not (source.link(convert) and convert.link(resample) and resample.link(capsfilter) and capsfilter.link(sink)):
            raise AudioCaptureError("Could not link the stream pipeline")
        bus = pipeline.get_bus()
        pending = bytearray()
        try:
            if pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
                raise AudioCaptureError("Could not open the Reachy microphone")
            deadline = time.monotonic() + max_seconds
            while time.monotonic() < deadline and not stop_event.is_set():
                if cancel_event.is_set():
                    raise AudioCaptureError("capture cancelled")
                message = bus.pop_filtered(Gst.MessageType.ERROR)
                if message is not None:
                    error, _ = message.parse_error()
                    raise AudioCaptureError(f"Microphone error: {str(error.message)[:120]}")
                sample = sink.emit("try-pull-sample", 50 * Gst.MSECOND)
                if sample is None:
                    continue
                buffer = sample.get_buffer()
                pending += buffer.extract_dup(0, buffer.get_size())
                while len(pending) >= chunk_bytes and not stop_event.is_set():
                    on_chunk(bytes(pending[:chunk_bytes]))
                    del pending[:chunk_bytes]
            if cancel_event.is_set():
                raise AudioCaptureError("capture cancelled")
            remainder = len(pending) - (len(pending) % 2)
            if remainder and not stop_event.is_set():
                on_chunk(bytes(pending[:remainder]))
        finally:
            pipeline.set_state(Gst.State.NULL)

    def describe(self) -> dict[str, Any]:
        return {
            "backend": "gstreamer-pulse-appsink",
            "device_description": self.device_description,
            "resolved": self.device_name is not None,
            "streams": self.streams,
        }
