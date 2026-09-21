"""Speaker and microphone resilience: fail fast, degrade visibly, recover quietly."""
from __future__ import annotations

from pathlib import Path
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from reachy_learning.audio import gstreamer
from reachy_learning.audio.fakes import FakeAudioCapture, FakeAudioPlayback, FakeTextToSpeech
from reachy_learning.audio.ports import AudioClip, AudioTurnLock
from reachy_learning.config import Settings
from reachy_learning.speech.reachy import (
    DEGRADED_AFTER_FAILURES,
    MICROPHONE_SILENCE,
    SPEAKER_UNAVAILABLE,
    ReachyMicrophone,
    ReachyMicrophoneState,
    ReachySpeaker,
    ReachySpeakerState,
)
from reachy_learning.speech.stt import NoSpeechDetected, SpeechToTextPort, Transcript, _require_audible_wav
from reachy_learning.web.app import AudioDevices, create_app


def wait_until(predicate, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition was not met in time")


# ---- GStreamer playback start bound -----------------------------------------


class _FakeState:
    NULL, PAUSED, PLAYING = "null", "paused", "playing"


class _FakeMessageType:
    EOS, ERROR = 1, 2

    def __or__(self, other):  # pragma: no cover - operator support only
        return self


class _FakeBus:
    def __init__(self, pipeline: "_FakePipeline") -> None:
        self.pipeline = pipeline

    def timed_pop_filtered(self, timeout_ns: int, _types: Any) -> Any:
        time.sleep(timeout_ns / 1_000_000_000)
        if self.pipeline.emit_eos:
            self.pipeline.emit_eos = False
            return SimpleNamespace(type=_FakeMessageType.EOS)
        return None


class _FakePipeline:
    def __init__(self, *, reaches_playing: bool) -> None:
        self.reaches_playing = reaches_playing
        self.state = _FakeState.NULL
        self.elements: list[Any] = []
        self.emit_eos = False
        self.states: list[str] = []

    def add(self, element: Any) -> None:
        self.elements.append(element)

    def set_state(self, state: str) -> str:
        self.states.append(state)
        if state == _FakeState.PLAYING and not self.reaches_playing:
            # Asynchronous start that never completes, as seen when the XMOS DSP halts.
            self.state = _FakeState.PAUSED if False else "ready"
            return "async"
        self.state = state
        return "success"

    def get_state(self, _timeout: int) -> tuple[str, str, str]:
        return ("success", self.state, "void")

    def get_bus(self) -> _FakeBus:
        return _FakeBus(self)


class _FakeElement:
    def __init__(self) -> None:
        self.properties: dict[str, Any] = {}
        self.emitted: list[str] = []

    def set_property(self, name: str, value: Any) -> None:
        self.properties[name] = value

    def link(self, _other: Any) -> bool:
        return True

    def emit(self, signal: str, *_args: Any) -> None:
        self.emitted.append(signal)


def _fake_gst(pipeline: _FakePipeline) -> Any:
    return SimpleNamespace(
        Pipeline=SimpleNamespace(new=lambda _name: pipeline),
        ElementFactory=SimpleNamespace(make=lambda _kind, _name: _FakeElement()),
        Caps=SimpleNamespace(from_string=lambda text: text),
        Format=SimpleNamespace(TIME="time"),
        Buffer=SimpleNamespace(new_wrapped=lambda pcm: SimpleNamespace(pcm=pcm, pts=None, duration=None)),
        State=_FakeState,
        StateChangeReturn=SimpleNamespace(FAILURE="failure"),
        MessageType=_FakeMessageType,
        SECOND=1_000_000_000,
        MSECOND=1_000_000,
    )


def test_gstreamer_playback_fails_fast_when_pipeline_never_plays(monkeypatch: pytest.MonkeyPatch) -> None:
    pipeline = _FakePipeline(reaches_playing=False)
    monkeypatch.setattr(gstreamer, "_gst", lambda: _fake_gst(pipeline))
    monkeypatch.setattr(gstreamer, "find_pulse_device", lambda kind, description: "fake-sink")
    playback = gstreamer.GStreamerPlayback(start_timeout_seconds=0.3)
    clip = AudioClip(sample_rate=16_000, channels=1, pcm=bytes(16_000 * 2 * 20))  # a 20 s clip
    results: list[str | None] = []
    done = threading.Event()

    def finished(detail: str | None) -> None:
        results.append(detail)
        done.set()

    started = time.monotonic()
    playback.play(clip, finished)
    assert done.wait(2.0), "playback did not fail fast"
    elapsed = time.monotonic() - started
    assert elapsed < 1.5, f"took {elapsed:.2f}s instead of failing within the start bound"
    assert results == ["Speaker did not start within 0.3 s"]
    assert len(results[0]) <= 160
    assert pipeline.states[-1] == _FakeState.NULL
    assert playback.describe()["last_detail"] == results[0]
    assert playback.describe()["active"] is False


def test_gstreamer_playback_completes_normally_when_pipeline_plays(monkeypatch: pytest.MonkeyPatch) -> None:
    pipeline = _FakePipeline(reaches_playing=True)
    monkeypatch.setattr(gstreamer, "_gst", lambda: _fake_gst(pipeline))
    monkeypatch.setattr(gstreamer, "find_pulse_device", lambda kind, description: "fake-sink")
    playback = gstreamer.GStreamerPlayback(start_timeout_seconds=0.3)
    clip = AudioClip(sample_rate=16_000, channels=1, pcm=bytes(16_000 * 2))
    results: list[str | None] = []
    done = threading.Event()
    playback.play(clip, lambda detail: (results.append(detail), done.set()))
    time.sleep(0.15)
    pipeline.emit_eos = True
    assert done.wait(2.0)
    assert results == [None]
    assert playback.describe()["last_detail"] is None
    with pytest.raises(ValueError):
        gstreamer.GStreamerPlayback(start_timeout_seconds=0.0)


# ---- Reachy speaker degraded state --------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def make_speaker(playback: FakeAudioPlayback, *, tts: FakeTextToSpeech | None = None, clock: Clock | None = None) -> tuple[ReachySpeaker, list[tuple[int, str, str | None]]]:
    reports: list[tuple[int, str, str | None]] = []
    speaker = ReachySpeaker(
        tts=tts or FakeTextToSpeech(),
        playback=playback,
        turn_lock=AudioTurnLock(),
        clock=clock or Clock(),
        degraded_retry_seconds=10.0,
    )

    def handler(revision: int, action: str, detail: str | None) -> dict[str, Any]:
        reports.append((revision, action, detail))
        return {"accepted": speaker.presentation_transition(action, detail), "duplicate": False, "stale": False}

    speaker.on_transition = handler
    return speaker, reports


def test_speaker_enters_degraded_state_after_two_playback_failures_and_recovers() -> None:
    clock = Clock()
    playback = FakeAudioPlayback(auto_complete=False, fail_on_play=True)
    speaker, reports = make_speaker(playback, clock=clock)
    try:
        speaker.speak("First try", revision=1)
        wait_until(lambda: speaker.state is ReachySpeakerState.ERROR)
        assert speaker.consecutive_failures == 1 and not speaker.degraded
        assert speaker.turn_lock.owner is None
        speaker.speak("Second try", revision=2)
        wait_until(lambda: speaker.state is ReachySpeakerState.ERROR and speaker.revision == 2)
        assert speaker.consecutive_failures == DEGRADED_AFTER_FAILURES and speaker.degraded
        assert speaker.snapshot()["diagnostic"] == SPEAKER_UNAVAILABLE
        assert reports[-1][1] == "error" and reports[-1][2].startswith(SPEAKER_UNAVAILABLE)
        plays_before = list(playback.commands).count("play")

        # Degraded: a new event fails immediately without touching the speaker.
        speaker.speak("Third try", revision=3)
        wait_until(lambda: speaker.state is ReachySpeakerState.ERROR and speaker.revision == 3)
        assert list(playback.commands).count("play") == plays_before
        assert reports[-1] == (3, "error", SPEAKER_UNAVAILABLE)
        assert speaker.turn_lock.owner is None

        # After the retry window, one real attempt is made; success clears degraded.
        playback.fail_on_play = False
        clock.now += 11.0
        speaker.speak("Fourth try", revision=4)
        wait_until(lambda: playback.state == "playing")
        assert list(playback.commands).count("play") == plays_before + 1
        playback.finish()
        wait_until(lambda: speaker.state is ReachySpeakerState.COMPLETED)
        assert not speaker.degraded and speaker.consecutive_failures == 0
        assert speaker.snapshot()["diagnostic"] is None
    finally:
        speaker.close()


def test_speaker_degrades_on_consecutive_synthesis_failures_and_busy_does_not_count() -> None:
    tts = FakeTextToSpeech(fail=True)
    playback = FakeAudioPlayback(auto_complete=False)
    speaker, reports = make_speaker(playback, tts=tts)
    try:
        speaker.speak("One", revision=1)
        wait_until(lambda: speaker.state is ReachySpeakerState.ERROR)
        speaker.speak("Two", revision=2)
        wait_until(lambda: speaker.state is ReachySpeakerState.ERROR and speaker.revision == 2)
        assert speaker.degraded
        assert "synthesis failed" in reports[-1][2]
        assert reports[-1][2].startswith(SPEAKER_UNAVAILABLE)
        assert len(tts.texts) == 2
        speaker.speak("Three", revision=3)
        wait_until(lambda: speaker.revision == 3 and speaker.state is ReachySpeakerState.ERROR)
        assert len(tts.texts) == 2, "degraded speaker must not synthesize again before the retry window"
    finally:
        speaker.close()

    # Audio-turn contention is not a device failure.
    playback = FakeAudioPlayback(auto_complete=False)
    speaker, reports = make_speaker(playback)
    speaker.clock = time.monotonic  # the turn wait needs a running clock
    speaker.turn_wait_seconds = 0.05
    try:
        speaker.turn_lock.acquire(AudioTurnLock.MICROPHONE)
        speaker.speak("Busy", revision=1)
        wait_until(lambda: speaker.state is ReachySpeakerState.ERROR)
        speaker.speak("Busy again", revision=2)
        wait_until(lambda: speaker.state is ReachySpeakerState.ERROR and speaker.revision == 2)
        assert speaker.consecutive_failures == 0 and not speaker.degraded
    finally:
        speaker.turn_lock.release(AudioTurnLock.MICROPHONE)
        speaker.close()
    with pytest.raises(ValueError):
        ReachySpeaker(tts=FakeTextToSpeech(), playback=FakeAudioPlayback(), turn_lock=AudioTurnLock(), degraded_retry_seconds=0.1)


def test_degraded_speaker_releases_learner_input_through_the_app(tmp_path: Path) -> None:
    playback = FakeAudioPlayback(auto_complete=False, fail_on_play=True)
    settings = Settings(
        database_path=tmp_path / "degraded.db",
        speech_output_adapter="reachy",
        microphone_adapter="reachy",
        tts_engine="fake",
        presentation_watchdog_seconds=5.0,
    )
    app = create_app(
        settings,
        audio=AudioDevices(tts=FakeTextToSpeech(), playback=playback, capture=FakeAudioCapture()),
    )
    with TestClient(app) as client:
        client.post("/api/session/start", json={"learner": "degraded", "lesson_type": "math"})
        wait_until(lambda: client.get("/api/state").json()["presentation"]["active"]["lifecycle"] == "completed")
        first = client.get("/api/state?developer=true").json()["presentation"]["last_error"]["detail"]
        assert first == "fake playback failure"
        client.post("/api/control/repeat")
        wait_until(lambda: client.get("/api/device/diagnostics").json()["reachy_speaker"]["degraded"])
        wait_until(lambda: client.get("/api/state").json()["presentation"]["active"]["lifecycle"] == "completed")
        diagnostics = client.get("/api/device/diagnostics").json()["reachy_speaker"]
        assert diagnostics["diagnostic"] == SPEAKER_UNAVAILABLE
        state = client.get("/api/state?developer=true").json()
        assert state["presentation"]["last_error"]["detail"].startswith(SPEAKER_UNAVAILABLE)
        assert state["presentation"]["active"]["lifecycle"] == "completed"
        # Input is released: the learner can still answer by typing.
        assert client.post("/api/answer", json={"answer": "1"}).status_code == 200


# ---- Reachy microphone silence diagnostic --------------------------------------


class _NeverCalledSTT(SpeechToTextPort):
    def __init__(self) -> None:
        self.calls = 0

    def status(self) -> dict[str, str | bool]:
        return {"backend": "never", "available": True, "detail": "ready"}

    def transcribe(self, audio_path: Path) -> Transcript:
        self.calls += 1
        return Transcript(text="four", backend="never")


def test_microphone_reports_digital_silence_distinctly(tmp_path: Path) -> None:
    stt = _NeverCalledSTT()
    microphone = ReachyMicrophone(
        capture=FakeAudioCapture(seconds=0.2, silent=True),
        stt=stt,
        turn_lock=AudioTurnLock(),
        speaker_active=lambda: False,
        max_seconds=1.0,
    )
    try:
        microphone.start()
        wait_until(lambda: microphone.state is ReachyMicrophoneState.ERROR)
        assert microphone.last_error == MICROPHONE_SILENCE
        assert "No speech was detected" not in microphone.last_error
        assert stt.calls == 0, "silent audio never reaches the transcriber"
        assert microphone.turn_lock.owner is None
        snapshot = microphone.snapshot()
        assert snapshot["silent_captures"] == 1 and snapshot["degraded"] is False
        microphone.start()
        wait_until(lambda: microphone.state is ReachyMicrophoneState.ERROR and microphone.captures == 2)
        snapshot = microphone.snapshot()
        assert snapshot["degraded"] is True and snapshot["diagnostic"] == MICROPHONE_SILENCE
        # A capture with signal clears the silence streak and transcribes normally.
        microphone.capture = FakeAudioCapture(seconds=0.2)
        microphone.start()
        wait_until(lambda: microphone.state is ReachyMicrophoneState.READY)
        assert stt.calls == 1 and microphone.consume().text == "four"
        assert microphone.snapshot()["degraded"] is False
    finally:
        microphone.close()

    # The generic no-speech message remains for quiet-but-not-silent audio.
    quiet = tmp_path / "quiet.wav"
    FakeAudioCapture(seconds=0.1, silent=True).record(quiet, max_seconds=1.0, stop_event=threading.Event(), cancel_event=threading.Event())
    with pytest.raises(NoSpeechDetected):
        _require_audible_wav(quiet)
