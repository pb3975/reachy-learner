"""Audio board health and the console-gated soft reboot; fake-backed, no USB."""
from __future__ import annotations

from pathlib import Path
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from reachy_learning.audio.board import OUTCOMES, AudioBoardMonitor, dsp_responding
from reachy_learning.audio.fakes import FakeAudioCapture, FakeAudioPlayback, FakeAudioStream, FakeTextToSpeech
from reachy_learning.config import Settings
from reachy_learning.speech.mock_provider import MockSpeechProvider
from reachy_learning.web.app import AudioDevices, create_app


class FakeDevice:
    def __init__(self, board: "FakeBoard") -> None:
        self.board = board
        self.closed = False

    def read(self, name: str) -> Any:
        self.board.reads.append(name)
        if self.board.halted:
            raise ValueError("Read attempt exceeds 100 times")
        return [0]

    def write(self, name: str, values: list[int]) -> None:
        self.board.writes.append((name, list(values)))
        if self.board.reject_reboot:
            raise ValueError("control write failed")
        if name == "REBOOT":
            self.board.rebooting = True
            self.board.halted = self.board.stays_halted

    def close(self) -> None:
        self.closed = True


class FakeBoard:
    """A bus-powered XVF3800 stand-in: halted reads fail; REBOOT drops it off the bus briefly."""

    def __init__(self, *, halted: bool = False, stays_halted: bool = False, reject_reboot: bool = False, missing: bool = False) -> None:
        self.halted = halted
        self.stays_halted = stays_halted
        self.reject_reboot = reject_reboot
        self.missing = missing
        self.rebooting = False
        self.reads: list[str] = []
        self.writes: list[tuple[str, list[int]]] = []
        self.opens = 0
        self.slept: list[float] = []

    def open(self) -> FakeDevice | None:
        self.opens += 1
        if self.missing:
            return None
        if self.rebooting:
            self.rebooting = False  # back after the settle time
        return FakeDevice(self)

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def make_monitor(board: FakeBoard, clock: Clock | None = None, **kwargs: Any) -> AudioBoardMonitor:
    return AudioBoardMonitor(board.open, clock=clock or Clock(), sleep=board.sleep, settle_seconds=12.0, probe_interval_seconds=30.0, **kwargs)


def test_probe_is_cached_and_honest() -> None:
    board = FakeBoard()
    clock = Clock()
    monitor = make_monitor(board, clock)
    assert monitor.dsp_responding() is True and board.opens == 1 and board.reads == ["AUDIO_MGR_MIC_GAIN", "AEC_NUM_MICS", "PP_AGCONOFF"]
    assert monitor.dsp_responding() is True and board.opens == 1  # cached
    board.halted = True
    assert monitor.ready() is True  # still the cached answer
    clock.now += 31
    assert monitor.dsp_responding() is False and board.opens == 2
    assert monitor.ready() is False
    snapshot = monitor.snapshot()
    assert snapshot["dsp_responding"] is False and snapshot["last_probe_error"] == "DSP control reads fail"
    assert snapshot["available"] is True and snapshot["capture_silent_streak"] == 0 and snapshot["resets"] == 0
    assert monitor.probe(force=True) is False and board.opens == 3

    missing = make_monitor(FakeBoard(missing=True))
    assert missing.dsp_responding() is None and "no Reachy Mini Audio" in missing.last_probe_error
    assert missing.ready() is True  # unknown is not "halted"
    none = AudioBoardMonitor(None)
    assert none.available is False and none.dsp_responding() is None and none.ready() is True
    assert none.snapshot()["last_probe_error"] == "audio control SDK is not installed"
    assert dsp_responding(FakeDevice(FakeBoard(halted=True))) is False
    with pytest.raises(ValueError):
        AudioBoardMonitor(None, settle_seconds=0.1)


def test_reset_outcomes() -> None:
    healthy = FakeBoard()
    monitor = make_monitor(healthy)
    assert monitor.reset() == "healthy" and healthy.writes == [] and healthy.slept == []

    halted = FakeBoard(halted=True)
    monitor = make_monitor(halted)
    assert monitor.dsp_responding() is False
    assert monitor.reset() == "rebooted"
    assert halted.writes == [("REBOOT", [1])] and halted.slept == [12.0]
    assert monitor.dsp_responding() is True  # the reset refreshed the cached answer
    assert monitor.snapshot()["last_reset"]["outcome"] == "rebooted" and monitor.resets == 1
    assert monitor.snapshot()["last_probe_error"] is None

    stuck = FakeBoard(halted=True, stays_halted=True)
    monitor = make_monitor(stuck)
    assert monitor.reset() == "still_halted" and monitor.ready() is False

    rejecting = FakeBoard(halted=True, reject_reboot=True)
    assert make_monitor(rejecting).reset() == "unavailable"
    assert make_monitor(FakeBoard(missing=True)).reset() == "unavailable"
    assert AudioBoardMonitor(None).reset() == "unavailable"
    assert set(OUTCOMES) == {"healthy", "rebooted", "still_halted", "unavailable"}


def board_settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_path": tmp_path / "board.db",
        "speech_output_adapter": "reachy",
        "microphone_adapter": "reachy",
        "microphone_stt": "stream",
        "speech_provider": "mock",
        "tts_engine": "fake",
        "presentation_watchdog_seconds": 2.0,
        "microphone_max_seconds": 2.0,
        "auto_listen": "on",
        "voice_confirmation": "voice",
    }
    values.update(overrides)
    return Settings(**values)


def wait_until(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition was not met in time")


def test_diagnostics_reset_endpoint_and_auto_listen_gate(tmp_path: Path) -> None:
    board = FakeBoard(halted=True)
    monitor = make_monitor(board)
    app = create_app(
        board_settings(tmp_path),
        audio=AudioDevices(tts=FakeTextToSpeech(), playback=FakeAudioPlayback(auto_complete=True), capture=FakeAudioCapture(), stream=FakeAudioStream(seconds=0.5, silent=True, hold_after=True)),
        speech_provider_factory=MockSpeechProvider,
        audio_board=monitor,
    )
    with TestClient(app) as client:
        diagnostics = client.get("/api/device/diagnostics").json()
        assert diagnostics["audio_board"]["dsp_responding"] is False
        assert diagnostics["audio_board"]["capture_silent_streak"] == 0
        # Auto-listen never starts while the DSP is not responding.
        client.post("/api/session/start?developer=true", json={"learner": "board", "lesson_type": "math"})
        wait_until(lambda: client.get("/api/state").json()["presentation"]["active"]["lifecycle"] == "completed")
        time.sleep(0.3)
        voice = client.get("/api/device/diagnostics").json()["voice_turns"]
        assert voice["skips"].get("audio_board") == 1 and voice["phase"] == "done"
        assert client.get("/api/microphone/status").json()["state"] == "idle"
        # The silent streak is the microphone's own count.
        app.state.reachy_microphone.consecutive_silent = 2
        assert client.get("/api/device/diagnostics").json()["audio_board"]["capture_silent_streak"] == 2
        # The console reset runs the soft reboot and reports the outcome.
        result = client.post("/api/parent/audio/reset").json()
        assert result["outcome"] == "rebooted" and board.writes == [("REBOOT", [1])]
        assert result["audio_board"]["dsp_responding"] is True and result["audio_board"]["last_reset"]["outcome"] == "rebooted"
        assert client.get("/api/device/diagnostics").json()["audio_board"]["dsp_responding"] is True
        assert client.post("/api/parent/audio/reset").json()["outcome"] == "healthy"
        # A tailnet identity outside the allowlist is refused like every other route.
        assert client.post("/api/parent/audio/reset", headers={"tailscale-user-login": "stranger@example.com"}).status_code == 200  # no allowlist configured

    settings = board_settings(tmp_path, database_path=tmp_path / "allow.db", tailnet_allowed_logins=("owner@example.com",))
    app = create_app(
        settings,
        audio=AudioDevices(tts=FakeTextToSpeech(), playback=FakeAudioPlayback(auto_complete=True), capture=FakeAudioCapture(), stream=FakeAudioStream()),
        speech_provider_factory=MockSpeechProvider,
        audio_board=make_monitor(FakeBoard()),
    )
    with TestClient(app) as client:
        assert client.post("/api/parent/audio/reset", headers={"tailscale-user-login": "stranger@example.com"}).status_code == 403
        assert client.post("/api/parent/audio/reset", headers={"tailscale-user-login": "owner@example.com"}).json()["outcome"] == "healthy"
        assert client.post("/api/parent/audio/reset").json()["outcome"] == "healthy"


def test_reset_is_unavailable_without_a_board(tmp_path: Path) -> None:
    app = create_app(Settings(database_path=tmp_path / "plain.db"))
    with TestClient(app) as client:
        assert client.get("/api/device/diagnostics").json()["audio_board"] is None
        assert client.post("/api/parent/audio/reset").status_code == 409
    app = create_app(
        board_settings(tmp_path, database_path=tmp_path / "nosdk.db", auto_listen="off", voice_confirmation="tap"),
        audio=AudioDevices(tts=FakeTextToSpeech(), playback=FakeAudioPlayback(), capture=FakeAudioCapture(), stream=FakeAudioStream()),
        speech_provider_factory=MockSpeechProvider,
        audio_board=AudioBoardMonitor(None),
    )
    with TestClient(app) as client:
        board = client.get("/api/device/diagnostics").json()["audio_board"]
        assert board["available"] is False and board["dsp_responding"] is None
        assert client.post("/api/parent/audio/reset").status_code == 409


def test_watchdog_resets_a_halted_board_only_while_idle_and_within_cooldown() -> None:
    board = FakeBoard(halted=True)
    clock = Clock()
    monitor = make_monitor(board, clock)
    busy = {"value": True}
    recovered: list[str] = []
    monitor.on_recovered = lambda: recovered.append("yes")
    monitor.watchdog_busy = lambda: busy["value"]
    with pytest.raises(ValueError):
        monitor.start_watchdog(interval_seconds=1.0)
    # Busy audio: no probe, no reset.
    assert monitor.watchdog_check() is None and board.opens == 0
    busy["value"] = False
    assert monitor.watchdog_check() == "rebooted" and board.writes == [("REBOOT", [1])] and recovered == ["yes"]
    assert monitor.watchdog_resets == 1 and monitor.snapshot()["watchdog"]["last_outcome"] == "rebooted"
    # Halts again inside the cooldown: the watchdog waits.
    board.halted = True
    assert monitor.watchdog_check() is None and monitor.watchdog_resets == 1
    clock.now += 601
    assert monitor.watchdog_check() == "rebooted" and monitor.watchdog_resets == 2
    # A healthy board is only probed.
    assert monitor.watchdog_check() is None and monitor.watchdog_checks == 5
    # The thread form starts and stops cleanly and is a no-op without an opener.
    monitor.start_watchdog(interval_seconds=5.0, cooldown_seconds=30.0)
    assert monitor.snapshot()["watchdog"]["enabled"] is True
    monitor.stop_watchdog()
    assert monitor.snapshot()["watchdog"]["enabled"] is False
    none = AudioBoardMonitor(None)
    none.start_watchdog()
    assert none.snapshot()["watchdog"]["enabled"] is False


def test_watchdog_setting_and_recovery_resume_auto_listen(tmp_path: Path) -> None:
    from reachy_learning.speech.mock_provider import MockSpeechProvider as _Mock

    with pytest.raises(ValueError, match="audio_board_watchdog"):
        Settings(database_path=tmp_path / "w.db", audio_board_watchdog="maybe")
    with pytest.raises(ValueError, match="interval"):
        Settings(database_path=tmp_path / "w.db", audio_board_watchdog_interval_seconds=1.0)
    board = FakeBoard(halted=True)
    monitor = make_monitor(board)
    app = create_app(
        board_settings(tmp_path, database_path=tmp_path / "resume.db", audio_board_watchdog="on", audio_board_watchdog_interval_seconds=3600.0),
        audio=AudioDevices(tts=FakeTextToSpeech(), playback=FakeAudioPlayback(auto_complete=True), capture=FakeAudioCapture(), stream=FakeAudioStream(seconds=0.5, hold_after=True)),
        speech_provider_factory=_Mock,
        audio_board=monitor,
    )
    with TestClient(app) as client:
        assert client.get("/api/device/diagnostics").json()["audio_board"]["watchdog"]["enabled"] is True
        client.post("/api/session/start?developer=true", json={"learner": "resume", "lesson_type": "math"})
        wait_until(lambda: client.get("/api/state").json()["presentation"]["active"]["lifecycle"] == "completed")
        time.sleep(0.3)
        assert client.get("/api/microphone/status").json()["voice_turn"]["phase"] == "done"
        # The watchdog (or the console) reboots the board: auto-listen resumes on the same question
        # (the instant mock fixture then keeps answering every following question by voice).
        assert monitor.watchdog_check() == "rebooted"
        wait_until(lambda: client.get("/api/state?developer=true").json()["attempts"] >= 1, timeout=8.0)
        assert client.get("/api/state?developer=true").json()["last_attempt"]["confirmation"] == "voice_echo"
        client.post("/api/session/stop")
    assert monitor.snapshot()["watchdog"]["enabled"] is False
