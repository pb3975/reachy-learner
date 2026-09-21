"""Reachy's own microphone streamed through the speech gateway (mock and fake Muse)."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from reachy_learning.audio.fakes import FakeAudioCapture, FakeAudioPlayback, FakeAudioStream, FakeTextToSpeech
from reachy_learning.audio.ports import AudioTurnLock
from reachy_learning.config import Settings
from reachy_learning.speech.mock_provider import MockSpeechProvider
from reachy_learning.speech.muse import MuseSpeechProvider
from reachy_learning.speech.provider import SpeechGateway
from reachy_learning.speech.reachy import MICROPHONE_SILENCE, NO_SPEECH, ReachyMicrophone, ReachyMicrophoneState
from reachy_learning.speech.stt import SpeechToTextPort, Transcript
from reachy_learning.web.app import AudioDevices, create_app

_muse_tests = importlib.util.spec_from_file_location("test_muse_provider", Path(__file__).with_name("test_muse_provider.py"))
_muse_module = importlib.util.module_from_spec(_muse_tests)
assert _muse_tests.loader is not None
_muse_tests.loader.exec_module(_muse_module)
FakeMuseServer = _muse_module.FakeMuseServer
CHILD_FIVE = _muse_module.CHILD_FIVE
KEY = _muse_module.KEY


def wait_until(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition was not met in time")


class NeverSTT(SpeechToTextPort):
    def __init__(self) -> None:
        self.calls = 0

    def status(self) -> dict[str, str | bool]:
        return {"backend": "never", "available": True, "detail": "ready"}

    def transcribe(self, audio_path: Path) -> Transcript:
        self.calls += 1
        raise AssertionError("stream mode must not use file transcription")


def make_microphone(
    *,
    stream: FakeAudioStream | None = None,
    provider_factory=None,
    gated: dict[str, bool] | None = None,
    lock: AudioTurnLock | None = None,
    max_seconds: float = 2.0,
    fixture: str = "four",
) -> tuple[ReachyMicrophone, SpeechGateway, NeverSTT]:
    gated = gated if gated is not None else {"value": False}
    lock = lock or AudioTurnLock()
    factory = provider_factory or (lambda: _FixtureMock(fixture))
    gateway = SpeechGateway(factory, turn_lock=lock, input_gated=lambda: gated["value"])
    stt = NeverSTT()
    microphone = ReachyMicrophone(
        capture=FakeAudioCapture(),
        stt=stt,
        turn_lock=lock,
        speaker_active=lambda: gated["value"],
        max_seconds=max_seconds,
        mode="stream",
        stream=stream or FakeAudioStream(seconds=1.0),
        gateway=gateway,
    )
    return microphone, gateway, stt


class _FixtureMock(MockSpeechProvider):
    def __init__(self, fixture: str) -> None:
        super().__init__()
        self._fixture = fixture

    def connect(self, on_event, *, fixture_id=None) -> None:
        super().connect(on_event, fixture_id=self._fixture)


def test_stream_mode_requires_stream_and_gateway() -> None:
    with pytest.raises(ValueError, match="Stream mode"):
        ReachyMicrophone(capture=FakeAudioCapture(), stt=NeverSTT(), turn_lock=AudioTurnLock(), speaker_active=lambda: False, mode="stream")
    with pytest.raises(ValueError, match="file or stream"):
        ReachyMicrophone(capture=FakeAudioCapture(), stt=NeverSTT(), turn_lock=AudioTurnLock(), speaker_active=lambda: False, mode="cloud")


def test_streamed_turn_ends_by_endpointing_and_proposes_for_confirmation() -> None:
    stream = FakeAudioStream(seconds=3.0, hold_after=True)
    microphone, gateway, stt = make_microphone(stream=stream, max_seconds=4.0, fixture="spelling_cat")
    try:
        started = time.monotonic()
        microphone.start()
        assert microphone.state is ReachyMicrophoneState.LISTENING
        assert gateway.turn_lock.owner == AudioTurnLock.MICROPHONE
        wait_until(lambda: microphone.state is ReachyMicrophoneState.READY)
        assert time.monotonic() - started < 3.5, "endpointing must stop the stream before max_seconds"
        assert stt.calls == 0
        assert gateway.turn_lock.owner is None
        transcript = microphone.consume()
        assert transcript is not None and transcript.text == "CAT" and transcript.backend == "speech_gateway"
        assert microphone.state is ReachyMicrophoneState.IDLE
        snapshot = microphone.snapshot()
        assert snapshot["mode"] == "stream" and snapshot["partial_text"] == "" and snapshot["captures"] == 1
        assert "mock" not in str(snapshot).lower()
    finally:
        microphone.close()


def test_partials_surface_while_listening_then_clear() -> None:
    # The never_ends fixture emits a partial but no speech_ended: the stream runs to max_seconds.
    microphone, gateway, _ = make_microphone(stream=FakeAudioStream(seconds=1.0, realtime=True), fixture="never_ends", max_seconds=1.5)
    try:
        microphone.start()
        wait_until(lambda: microphone.partial_text == "seven", timeout=2.0)
        assert microphone.snapshot()["partial_text"] == "seven"
        wait_until(lambda: microphone.state is ReachyMicrophoneState.ERROR, timeout=4.0)
        assert microphone.last_error == NO_SPEECH
        assert microphone.snapshot()["partial_text"] == ""
        assert gateway.turn_lock.owner is None
    finally:
        microphone.close()


def test_silence_diagnostic_timeout_and_release() -> None:
    microphone, gateway, _ = make_microphone(stream=FakeAudioStream(seconds=1.0, silent=True), fixture="silence", max_seconds=1.5)
    try:
        microphone.start()
        wait_until(lambda: microphone.state is ReachyMicrophoneState.ERROR)
        assert microphone.last_error == MICROPHONE_SILENCE
        assert microphone.snapshot()["silent_captures"] == 1
        assert gateway.turn_lock.owner is None
        assert microphone.consume() is None
    finally:
        microphone.close()


def test_gating_before_and_during_a_streamed_turn() -> None:
    gated = {"value": True}
    microphone, gateway, _ = make_microphone(gated=gated, stream=FakeAudioStream(seconds=1.0, realtime=True))
    try:
        with pytest.raises(RuntimeError, match="speaking"):
            microphone.start()
        assert gateway.turn_lock.owner is None
        gated["value"] = False
        microphone.start()
        wait_until(lambda: microphone.stream_chunks >= 2)
        gated["value"] = True  # Reachy starts speaking mid-turn
        wait_until(lambda: microphone.state is ReachyMicrophoneState.CANCELLED)
        assert gateway.turn_lock.owner is None
        assert gateway.consume_proposal() is None and microphone.consume() is None
    finally:
        microphone.close()


def test_cancel_and_at_most_one_capture_with_the_speaker_and_browser_sessions() -> None:
    lock = AudioTurnLock()
    microphone, gateway, _ = make_microphone(lock=lock, stream=FakeAudioStream(seconds=2.0, realtime=True), max_seconds=3.0)
    try:
        assert lock.acquire(AudioTurnLock.SPEAKER)
        with pytest.raises(RuntimeError, match="busy"):
            microphone.start()
        lock.release(AudioTurnLock.SPEAKER)
        microphone.start()
        with pytest.raises(RuntimeError, match="already"):
            microphone.start()
        with pytest.raises(RuntimeError, match="already open"):
            gateway.open_session()  # a browser streaming session cannot start alongside
        microphone.cancel()
        wait_until(lambda: microphone.state is ReachyMicrophoneState.CANCELLED and not gateway.active)
        assert lock.owner is None
        # A file-mode microphone turn blocks a browser session and vice versa through capture_busy.
        file_microphone = ReachyMicrophone(capture=FakeAudioCapture(wait_for_stop=True), stt=NeverSTT(), turn_lock=lock, speaker_active=lambda: False)
        browser_gateway = SpeechGateway(MockSpeechProvider, turn_lock=lock, input_gated=lambda: False, capture_busy=lambda: file_microphone.active)
        file_microphone.start()
        with pytest.raises(RuntimeError, match="busy"):
            browser_gateway.open_session()
        file_microphone.cancel()
        file_microphone.close()
    finally:
        microphone.close()


def test_provider_and_stream_failures_are_bounded() -> None:
    microphone, gateway, _ = make_microphone(provider_factory=lambda: MockSpeechProvider(fail_connect=True))
    with pytest.raises(RuntimeError, match="could not start"):
        microphone.start()
    assert microphone.state is ReachyMicrophoneState.IDLE and gateway.turn_lock.owner is None
    microphone.close()

    microphone, gateway, _ = make_microphone(stream=FakeAudioStream(fail=True))
    try:
        microphone.start()
        wait_until(lambda: microphone.state is ReachyMicrophoneState.ERROR)
        assert "capture failed" in microphone.last_error and gateway.turn_lock.owner is None
        assert not gateway.active
    finally:
        microphone.close()

    microphone, gateway, _ = make_microphone(fixture="fatal_error", stream=FakeAudioStream(seconds=1.0, realtime=True))
    try:
        microphone.start()
        wait_until(lambda: microphone.state is ReachyMicrophoneState.ERROR)
        assert "Speech service unavailable" in microphone.last_error or "speech session ended" in microphone.last_error
        assert gateway.turn_lock.owner is None
    finally:
        microphone.close()


def test_streamed_microphone_through_fake_muse_server() -> None:
    server = FakeMuseServer(script=CHILD_FIVE)
    try:
        microphone, gateway, stt = make_microphone(
            provider_factory=lambda: MuseSpeechProvider(api_key=KEY, url=server.url),
            stream=FakeAudioStream(seconds=1.0, hold_after=True),
            max_seconds=3.0,
        )
        try:
            microphone.start()
            wait_until(lambda: microphone.state is ReachyMicrophoneState.READY, timeout=6.0)
            assert microphone.consume().text == "five"
            assert server.saw_end_stream and stt.calls == 0
            assert gateway.turn_lock.owner is None
        finally:
            microphone.close()
    finally:
        server.stop()


# ---- through the app -----------------------------------------------------------


def stream_settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_path": tmp_path / "stream.db",
        "speech_output_adapter": "reachy",
        "microphone_adapter": "reachy",
        "microphone_stt": "stream",
        "speech_provider": "mock",
        "tts_engine": "fake",
        "presentation_watchdog_seconds": 2.0,
        "microphone_max_seconds": 3.0,
    }
    values.update(overrides)
    return Settings(**values)


def test_settings_require_a_provider_for_stream_mode(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="streaming speech provider"):
        Settings(database_path=tmp_path / "x.db", microphone_stt="stream")
    with pytest.raises(ValueError, match="microphone_stt"):
        Settings(database_path=tmp_path / "x.db", microphone_stt="cloud")


def test_app_streams_reachy_microphone_and_confirms_without_scoring(tmp_path: Path) -> None:
    playback = FakeAudioPlayback(auto_complete=True)
    stream = FakeAudioStream(seconds=1.0, hold_after=True, realtime=True)
    app = create_app(
        stream_settings(tmp_path),
        speech_to_text=NeverSTT(),
        audio=AudioDevices(tts=FakeTextToSpeech(), playback=playback, capture=FakeAudioCapture(), stream=stream),
    )
    gateway = app.state.speech_gateway
    with TestClient(app) as client:
        config = client.get("/api/child/config").json()["emulation"]
        assert config["microphone_mode"] == "stream" and config["streaming_speech"] is True
        client.post("/api/session/start", json={"learner": "stream", "lesson_type": "math"})
        wait_until(lambda: client.get("/api/state").json()["presentation"]["active"]["lifecycle"] == "completed")
        # A turn that never endpoints keeps the microphone busy for the whole stream.
        gateway._provider_factory = lambda: _FixtureMock("never_ends")
        started = client.post("/api/microphone/start").json()
        assert started["state"] == "listening" and started["mode"] == "stream"
        assert client.post("/api/microphone/start").status_code == 409
        # The browser streaming path is refused while Reachy's microphone streams.
        with client.websocket_connect("/api/speech/realtime") as socket:
            socket.send_json({"type": "start"})
            assert "already open" in socket.receive_json()["detail"]
        wait_until(lambda: client.get("/api/microphone/status").json()["state"] == "error", timeout=6.0)
        assert client.get("/api/microphone/status").json()["last_error"] == NO_SPEECH
        gateway._provider_factory = MockSpeechProvider
        stream.realtime = False
        assert client.post("/api/microphone/start").json()["state"] == "listening"
        wait_until(lambda: client.get("/api/microphone/status").json()["state"] == "ready", timeout=6.0)
        assert client.get("/api/state?developer=true").json()["attempts"] == 0
        proposal = client.post("/api/microphone/transcript").json()
        assert proposal["transcript"]["text"] == "four" and proposal["confirmation_required"] is True
        assert proposal["transcript"]["backend"] == "speech_gateway"
        assert client.get("/api/device/diagnostics").json()["audio_turn"] == {"owner": None}
        assert "mock" not in str(client.get("/api/microphone/status").json()).lower()
        # Nothing is scored until the confirmed answer goes through the answer API.
        assert client.post("/api/answer?developer=true", json={"answer": "four"}).json()["attempts"] == 1
        # Speech starting mid-turn cancels a streamed capture.
        wait_until(lambda: client.get("/api/state").json()["presentation"]["active"]["lifecycle"] == "completed")
        gateway._provider_factory = lambda: _FixtureMock("never_ends")
        stream.seconds = 3.0
        stream.realtime = True
        assert client.post("/api/microphone/start").json()["state"] == "listening"
        client.post("/api/presentation/control/repeat?developer=true")
        wait_until(lambda: client.get("/api/microphone/status").json()["state"] == "cancelled")
        wait_until(lambda: client.get("/api/state").json()["presentation"]["active"]["lifecycle"] == "completed")
        assert client.post("/api/microphone/transcript").json()["transcript"] is None
        assert client.get("/api/device/diagnostics").json()["audio_turn"] == {"owner": None}
