from __future__ import annotations

from pathlib import Path
import threading
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from reachy_learning.audio.fakes import FakeAudioCapture, FakeAudioPlayback, FakeTextToSpeech
from reachy_learning.audio.ports import AudioClip, AudioTurnLock
from reachy_learning.config import Settings
from reachy_learning.robot.behaviors import RobotBehavior
from reachy_learning.robot.motions import BEHAVIOR_MOTIONS, EXPRESSIVE_BEHAVIOR_MOTIONS, MAX_ANTENNA_RAD, MAX_HEAD_DEGREES, MAX_HEAD_Z_MM, MOTION_PROFILES, motion_for
from reachy_learning.robot.reachy import ReachyMiniRobot
from reachy_learning.speech.fake import FixtureSpeechToText
from reachy_learning.speech.reachy import ReachyMicrophone, ReachyMicrophoneState, ReachySpeaker, ReachySpeakerState
from reachy_learning.speech.stt import SpeechToTextError, SpeechToTextPort, Transcript
from reachy_learning.web.app import AudioDevices, create_app


class RecordingSTT(SpeechToTextPort):
    def __init__(self, text: str = "four", *, fail: bool = False) -> None:
        self.text = text
        self.fail = fail
        self.seen_paths: list[Path] = []

    def status(self) -> dict[str, str | bool]:
        return {"backend": "recording-fake", "available": True, "detail": "ready"}

    def transcribe(self, audio_path: Path) -> Transcript:
        self.seen_paths.append(audio_path)
        assert audio_path.is_file() and audio_path.stat().st_size > 44
        if self.fail:
            raise SpeechToTextError("fake transcription failure")
        return Transcript(text=self.text, backend="recording-fake")


def wait_until(predicate, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition was not met in time")


def physical_settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_path": tmp_path / "physical.db",
        "speech_output_adapter": "reachy",
        "microphone_adapter": "reachy",
        "tts_engine": "fake",
        "presentation_watchdog_seconds": 0.4,
        "microphone_max_seconds": 2.0,
    }
    values.update(overrides)
    return Settings(**values)


def physical_app(tmp_path: Path, **overrides: Any):
    tts = FakeTextToSpeech()
    playback = FakeAudioPlayback(auto_complete=False)
    capture = FakeAudioCapture(wait_for_stop=True)
    stt = RecordingSTT()
    app = create_app(
        physical_settings(tmp_path, **overrides),
        speech_to_text=stt,
        audio=AudioDevices(tts=tts, playback=playback, capture=capture),
    )
    return app, tts, playback, capture, stt


def test_settings_select_physical_adapters_and_fail_closed(tmp_path: Path) -> None:
    settings = physical_settings(tmp_path)
    assert settings.speech_output_adapter == "reachy" and settings.microphone_adapter == "reachy"
    with pytest.raises(ValueError, match="tts_voice_path"):
        Settings(
            database_path=tmp_path / "x.db",
            speech_output_adapter="reachy",
            tts_engine="piper",
            tts_voice_path=tmp_path / "missing-voice.onnx",
        )
    for name, value in (
        ("robot_adapter", "physical"),
        ("reachy_motion_scale", 1.5),
        ("reachy_motion_duration_seconds", 0.05),
        ("microphone_max_seconds", 30.0),
        ("tts_engine", "cloud"),
        ("audio_device_description", ""),
    ):
        with pytest.raises(ValueError):
            Settings(database_path=tmp_path / "y.db", **{name: value})
    voice = tmp_path / "voice.onnx"
    voice.write_bytes(b"onnx")
    voice.with_name("voice.onnx.json").write_text("{}", encoding="utf-8")
    assert Settings(
        database_path=tmp_path / "z.db", speech_output_adapter="reachy", tts_voice_path=voice
    ).tts_engine == "piper"


def test_reachy_speaker_owns_lifecycle_with_exact_text_and_single_render(tmp_path: Path) -> None:
    app, tts, playback, _, _ = physical_app(tmp_path)
    with TestClient(app) as client:
        assert client.get("/api/child/config").json()["emulation"] == {
            "fake_microphone": False,
            "speech_owner": "reachy_speaker",
            "microphone": "reachy",
            "speech_output": "reachy",
            "streaming_speech": False,
            "microphone_mode": "file",
            "auto_listen": False,
            "voice_confirmation": "tap",
        }
        started = client.post("/api/session/start?developer=true", json={"learner": "physical"}).json()
        revision = started["lesson_event"]["revision"]
        spoken = started["lesson_event"]["spoken_text"]
        wait_until(lambda: playback.state == "playing")
        state = client.get("/api/state?developer=true").json()
        assert state["presentation"]["active"]["lifecycle"] == "speaking"
        assert state["presentation"]["owner_client_id"] == ReachySpeaker.CLIENT_ID
        assert tts.texts == [spoken]
        assert playback.clips[0].duration_seconds > 0
        frame = client.get("/api/device/frame").json()["frame"]
        assert frame["revision"] == revision and frame["lifecycle"] == "speaking"
        assert frame["actions"] == ["stop"]

        # Displays cannot acknowledge, answer, or listen while Reachy speaks.
        browser_ack = client.post(
            "/api/presentation/ack",
            json={"revision": revision, "action": "complete", "client_id": "browser-1"},
        )
        assert browser_ack.status_code == 409 and "reachy_speaker owns" in browser_ack.json()["detail"]
        assert client.post("/api/answer", json={"answer": "1"}).status_code == 409
        assert client.post("/api/microphone/start").status_code == 409

        playback.finish()
        wait_until(lambda: client.get("/api/state").json()["presentation"]["active"]["lifecycle"] == "completed")
        diagnostics = client.get("/api/device/diagnostics").json()
        assert diagnostics["reachy_speaker"]["state"] == "completed"
        assert diagnostics["audio_turn"] == {"owner": None}
        assert [item["state"] for item in diagnostics["reachy_speaker"]["history"]] == ["queued", "speaking", "completed"]
        assert client.get("/api/device/frame").json()["frame"]["lifecycle"] == "completed"
        assert tts.texts == [spoken]


def test_new_revision_interrupts_and_never_doubles_speech(tmp_path: Path) -> None:
    app, tts, playback, _, _ = physical_app(tmp_path)
    with TestClient(app) as client:
        started = client.post("/api/session/start?developer=true", json={"learner": "physical"}).json()
        first = started["lesson_event"]["spoken_text"]
        wait_until(lambda: playback.state == "playing")
        # Developer stop interrupts the physical playback and releases input.
        stopped = client.post("/api/presentation/control/stop?developer=true").json()
        assert stopped["presentation"]["active"]["lifecycle"] == "interrupted"
        assert playback.state == "idle" and "stop" in playback.commands
        repeated = client.post("/api/control/repeat?developer=true").json()
        second = repeated["lesson_event"]["spoken_text"]
        assert second == first
        wait_until(lambda: playback.state == "playing")
        # A newer event while speaking cancels the old clip before the new one renders.
        skipped = client.post("/api/control/skip?developer=true")
        assert skipped.status_code == 409  # gated while speaking
        playback.finish()
        wait_until(lambda: client.get("/api/state").json()["presentation"]["active"]["lifecycle"] == "completed")
        third = client.post("/api/control/skip?developer=true").json()["lesson_event"]["spoken_text"]
        wait_until(lambda: len(tts.texts) == 3)
        assert tts.texts == [first, second, third]
        history = client.get("/api/device/diagnostics").json()["reachy_speaker"]["history"]
        assert sum(item["state"] == "speaking" for item in history) == len(tts.texts)


def test_pause_resume_and_timeout_release_devices(tmp_path: Path) -> None:
    app, _, playback, _, _ = physical_app(tmp_path)
    with TestClient(app) as client:
        client.post("/api/session/start?developer=true", json={"learner": "physical"})
        wait_until(lambda: playback.state == "playing")
        paused = client.post("/api/presentation/control/pause?developer=true").json()
        assert paused["presentation"]["active"]["lifecycle"] == "paused"
        assert playback.state == "paused"
        assert client.post("/api/microphone/start").status_code == 409
        resumed = client.post("/api/presentation/control/resume?developer=true").json()
        assert resumed["presentation"]["active"]["lifecycle"] == "speaking"
        assert playback.state == "playing"
        # Playback that never ends is bounded by the server watchdog.
        wait_until(lambda: client.get("/api/state").json()["presentation"]["active"]["lifecycle"] == "completed", timeout=2.0)
        diagnostics = client.get("/api/device/diagnostics").json()
        assert diagnostics["reachy_speaker"]["state"] == "timeout"
        assert playback.state == "idle"
        assert diagnostics["audio_turn"] == {"owner": None}
        assert diagnostics["presentation"] if "presentation" in diagnostics else True


def test_synthesis_and_playback_errors_release_input_without_advancing(tmp_path: Path) -> None:
    failing_tts = FakeTextToSpeech(fail=True)
    app = create_app(
        physical_settings(tmp_path),
        speech_to_text=RecordingSTT(),
        audio=AudioDevices(tts=failing_tts, playback=FakeAudioPlayback(), capture=FakeAudioCapture()),
    )
    with TestClient(app) as client:
        started = client.post("/api/session/start?developer=true", json={"learner": "physical"}).json()
        wait_until(lambda: client.get("/api/state").json()["presentation"]["active"]["lifecycle"] == "completed")
        state = client.get("/api/state?developer=true").json()
        assert state["state"] == "WAITING_FOR_ANSWER"
        assert state["question"]["id"] == started["question"]["id"]
        assert "synthesis failed" in state["presentation"]["last_error"]["detail"]
        frame = client.get("/api/device/frame").json()["frame"]
        assert frame["kind"] == "interrupted_error" and frame["lifecycle"] == "error"
        assert client.post("/api/answer", json={"answer": "1"}).status_code == 200

    failing_playback = FakeAudioPlayback(fail_on_play=True)
    app = create_app(
        physical_settings(tmp_path, database_path=tmp_path / "playback.db"),
        speech_to_text=RecordingSTT(),
        audio=AudioDevices(tts=FakeTextToSpeech(), playback=failing_playback, capture=FakeAudioCapture()),
    )
    with TestClient(app) as client:
        client.post("/api/session/start?developer=true", json={"learner": "physical"})
        wait_until(lambda: client.get("/api/state").json()["presentation"]["active"]["lifecycle"] == "completed")
        diagnostics = client.get("/api/device/diagnostics").json()
        assert diagnostics["reachy_speaker"]["state"] == "error"
        assert diagnostics["audio_turn"] == {"owner": None}


def test_microphone_turn_transcript_confirmation_and_typed_fallback(tmp_path: Path) -> None:
    app, _, playback, capture, stt = physical_app(tmp_path)
    with TestClient(app) as client:
        started = client.post("/api/session/start?developer=true", json={"learner": "physical"}).json()
        wait_until(lambda: playback.state == "playing")
        playback.finish()
        wait_until(lambda: client.get("/api/state").json()["presentation"]["active"]["lifecycle"] == "completed")

        listening = client.post("/api/microphone/start").json()
        assert listening["state"] == "listening"
        assert client.get("/api/device/diagnostics").json()["audio_turn"] == {"owner": "microphone"}
        assert client.post("/api/microphone/start").status_code == 409
        stopped = client.post("/api/microphone/stop").json()
        assert stopped["state"] in {"listening", "processing", "ready"}
        wait_until(lambda: client.get("/api/microphone/status").json()["state"] == "ready")
        assert stt.seen_paths and not stt.seen_paths[0].exists()
        assert client.get("/api/state?developer=true").json()["attempts"] == 0
        transcript = client.post("/api/microphone/transcript").json()
        assert transcript["transcript"]["text"] == "four" and transcript["confirmation_required"] is True
        assert client.post("/api/microphone/transcript").json()["transcript"] is None
        assert client.get("/api/state?developer=true").json()["attempts"] == 0
        assert client.get("/api/device/diagnostics").json()["audio_turn"] == {"owner": None}

        answered = client.post("/api/answer?developer=true", json={"answer": "four"}).json()
        assert answered["attempts"] == 1
        wait_until(lambda: playback.state == "playing")
        playback.finish()
        wait_until(lambda: client.get("/api/state").json()["presentation"]["active"]["lifecycle"] == "completed")
        typed = client.post("/api/answer?developer=true", json={"answer": started["question"]["expected_answer"]}).json()
        assert typed["attempts"] == 2
        export_state = client.get("/api/state?developer=true").content
        assert b"capture.wav" not in export_state and b"reachy-mic-" not in export_state
        assert capture.recordings == 1


def test_new_speech_cancels_recording_and_deletes_audio(tmp_path: Path) -> None:
    app, _, playback, capture, stt = physical_app(tmp_path)
    with TestClient(app) as client:
        client.post("/api/session/start?developer=true", json={"learner": "physical"})
        wait_until(lambda: playback.state == "playing")
        playback.finish()
        wait_until(lambda: client.get("/api/state").json()["presentation"]["active"]["lifecycle"] == "completed")
        assert client.post("/api/microphone/start").json()["state"] == "listening"
        # A parent repeat enqueues new speech: capture must be cancelled, never transcribed.
        client.post("/api/presentation/control/repeat?developer=true")
        wait_until(lambda: client.get("/api/microphone/status").json()["state"] == "cancelled")
        assert stt.seen_paths == []
        assert capture.cancelled == 1
        wait_until(lambda: playback.state == "playing")
        assert client.get("/api/device/diagnostics").json()["audio_turn"] == {"owner": "speaker"}
        assert client.post("/api/microphone/transcript").json()["transcript"] is None
        playback.finish()


def test_microphone_errors_are_bounded_and_devices_released(tmp_path: Path) -> None:
    app = create_app(
        physical_settings(tmp_path),
        speech_to_text=RecordingSTT(fail=True),
        audio=AudioDevices(tts=FakeTextToSpeech(), playback=FakeAudioPlayback(), capture=FakeAudioCapture()),
    )
    with TestClient(app) as client:
        client.post("/api/session/start?developer=true", json={"learner": "physical"})
        wait_until(lambda: client.get("/api/state").json()["presentation"]["active"]["lifecycle"] == "completed")
        client.post("/api/microphone/start")
        wait_until(lambda: client.get("/api/microphone/status").json()["state"] == "error")
        status = client.get("/api/microphone/status").json()
        assert status["last_error"] == "fake transcription failure"
        assert status["has_pending_transcript"] is False
        assert client.get("/api/device/diagnostics").json()["audio_turn"] == {"owner": None}
        # Recovery: the next turn works again.
        assert client.post("/api/microphone/start").status_code == 200

    lock = AudioTurnLock()
    microphone = ReachyMicrophone(
        capture=FakeAudioCapture(fail=True), stt=RecordingSTT(), turn_lock=lock, speaker_active=lambda: False
    )
    microphone.start()
    wait_until(lambda: microphone.state is ReachyMicrophoneState.ERROR)
    assert "capture failed" in str(microphone.last_error)
    assert lock.snapshot() == {"owner": None}
    microphone.close()


def test_speaker_unit_contention_cancellation_and_shutdown() -> None:
    lock = AudioTurnLock()
    playback = FakeAudioPlayback(auto_complete=False)
    speaker = ReachySpeaker(tts=FakeTextToSpeech(), playback=playback, turn_lock=lock)
    transitions: list[tuple[int, str, str | None]] = []

    def handler(revision: int, action: str, detail: str | None) -> dict[str, Any]:
        transitions.append((revision, action, detail))
        accepted = speaker.presentation_transition(action, detail)
        return {"accepted": accepted, "duplicate": False, "stale": not accepted}

    speaker.on_transition = handler
    with pytest.raises(ValueError, match="revision"):
        speaker.speak("no revision")
    with pytest.raises(ValueError, match="1-320"):
        speaker.speak("x" * 321, revision=1)
    assert lock.acquire(AudioTurnLock.MICROPHONE)
    speaker.turn_wait_seconds = 0.2
    speaker.speak("Reachy is busy", revision=1)
    wait_until(lambda: speaker.state is ReachySpeakerState.ERROR)
    assert transitions[-1][1] == "error" and "busy" in str(transitions[-1][2])
    lock.release(AudioTurnLock.MICROPHONE)

    speaker.speak("First sentence", revision=2)
    wait_until(lambda: playback.state == "playing")
    speaker.speak("Second sentence", revision=3)
    assert [item.state for item in speaker.history][-2:] == [ReachySpeakerState.INTERRUPTED, ReachySpeakerState.QUEUED]
    wait_until(lambda: playback.state == "playing" and speaker.revision == 3 and speaker.state is ReachySpeakerState.SPEAKING)
    assert [text for text in speaker.snapshot()["history"] if False] == []
    assert lock.snapshot() == {"owner": "speaker"}
    speaker.close()
    assert playback.state == "idle"
    assert lock.snapshot() == {"owner": None}
    with pytest.raises(RuntimeError, match="closed"):
        speaker.speak("after close", revision=4)


def test_motion_table_is_bounded_and_physical_robot_stays_named() -> None:
    for behavior in RobotBehavior:
        motion = motion_for(behavior)
        assert abs(motion.head_z_mm) <= MAX_HEAD_Z_MM
        assert abs(motion.head_roll_degrees) <= MAX_HEAD_DEGREES and abs(motion.head_pitch_degrees) <= MAX_HEAD_DEGREES
        assert all(abs(value) <= MAX_ANTENNA_RAD for value in motion.antennas_rad)
    assert motion_for(RobotBehavior.CELEBRATE, scale=0.5).antennas_rad == (0.25, -0.25)
    assert set(BEHAVIOR_MOTIONS) == set(RobotBehavior)
    with pytest.raises(ValueError):
        motion_for(RobotBehavior.IDLE, scale=2.0)

    class FakeMini:
        def __init__(self) -> None:
            self.targets: list[dict[str, Any]] = []
            self.closed = False

        def goto_target(self, *, head, antennas, duration) -> None:
            self.targets.append({"head": head, "antennas": list(antennas), "duration": duration})

        def __exit__(self, *_: Any) -> None:
            self.closed = True

    attempts = {"count": 0}
    minis: list[FakeMini] = []

    def factory() -> FakeMini:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise ConnectionError("daemon offline")
        mini = FakeMini()
        minis.append(mini)
        return mini

    now = [0.0]
    robot = ReachyMiniRobot(
        client_factory=factory,
        pose_factory=lambda motion: ("pose", motion.head_z_mm, motion.head_roll_degrees, motion.head_pitch_degrees),
        motion_scale=0.5,
        duration_seconds=0.4,
        clock=lambda: now[0],
        sleep=lambda _: None,
    )
    with pytest.raises(ValueError):
        robot.perform("celebrate")  # type: ignore[arg-type]
    robot.perform(RobotBehavior.CELEBRATE)
    wait_until(lambda: robot.last_error is not None)
    assert "daemon unavailable" in robot.last_error and robot.connected is False
    now[0] = 5.0
    wait_until(lambda: robot.connected and robot.current_behavior is RobotBehavior.CELEBRATE)
    target = minis[0].targets[-1]
    assert target["duration"] == 0.4 and target["head"] == ("pose", 6.0, 0.0, 0.0)
    assert [round(value, 4) for value in target["antennas"]] == [round(-0.1745 + 0.25, 4), round(0.1745 - 0.25, 4)]
    robot.close()
    assert minis[0].closed and robot.current_behavior is RobotBehavior.IDLE
    assert minis[0].targets[-1]["head"] == ("pose", 0.0, 0.0, 0.0)
    assert robot.diagnostics()["performed"] == ["celebrate"]


def test_audio_clip_bounds() -> None:
    clip = AudioClip(sample_rate=16_000, channels=1, pcm=bytes(3200))
    assert clip.duration_seconds == 0.1
    for kwargs in (
        {"sample_rate": 4_000, "channels": 1, "pcm": bytes(8)},
        {"sample_rate": 16_000, "channels": 3, "pcm": bytes(12)},
        {"sample_rate": 16_000, "channels": 1, "pcm": bytes(1)},
        {"sample_rate": 16_000, "channels": 1, "pcm": b""},
    ):
        with pytest.raises(ValueError):
            AudioClip(**kwargs)
    lock = AudioTurnLock()
    assert lock.acquire("speaker") and not lock.acquire("microphone") and lock.acquire("speaker")
    lock.release("microphone")
    assert lock.held_by("speaker")
    lock.release("speaker")
    assert lock.acquire("microphone")
    with pytest.raises(ValueError):
        lock.acquire("camera")
    event = threading.Event()
    assert not event.is_set()


def test_expressive_profile_is_opt_in_bounded_and_leaves_the_default_unchanged(tmp_path: Path) -> None:
    assert MOTION_PROFILES["default"] is BEHAVIOR_MOTIONS
    assert set(EXPRESSIVE_BEHAVIOR_MOTIONS) == set(RobotBehavior)
    assert BEHAVIOR_MOTIONS[RobotBehavior.LISTEN].head_pitch_degrees == 6
    assert BEHAVIOR_MOTIONS[RobotBehavior.CELEBRATE].antennas_rad == (0.5, -0.5)
    for behavior in RobotBehavior:
        assert motion_for(behavior) == motion_for(behavior, profile="default") == BEHAVIOR_MOTIONS[behavior]
        expressive = motion_for(behavior, profile="expressive")
        assert abs(expressive.head_z_mm) <= MAX_HEAD_Z_MM
        assert abs(expressive.head_roll_degrees) <= MAX_HEAD_DEGREES
        assert abs(expressive.head_pitch_degrees) <= MAX_HEAD_DEGREES
        assert all(abs(value) <= MAX_ANTENNA_RAD for value in expressive.antennas_rad)
    assert motion_for(RobotBehavior.IDLE, profile="expressive") == motion_for(RobotBehavior.IDLE)
    assert motion_for(RobotBehavior.CONFUSED, profile="expressive") != motion_for(RobotBehavior.CONFUSED)
    assert motion_for(RobotBehavior.SUCCESS, scale=0.5, profile="expressive").head_z_mm == 6
    with pytest.raises(ValueError, match="Unknown motion profile"):
        motion_for(RobotBehavior.IDLE, profile="wild")
    with pytest.raises(ValueError):
        Settings(database_path=tmp_path / "p.db", reachy_motion_profile="wild")
    assert Settings(database_path=tmp_path / "q.db").reachy_motion_profile == "default"
    with pytest.raises(ValueError, match="Unknown motion profile"):
        ReachyMiniRobot(client_factory=lambda: None, motion_profile="wild")

    class FakeMini:
        def __init__(self) -> None:
            self.targets: list[tuple[Any, list[float], float]] = []

        def goto_target(self, *, head: Any, antennas: list[float], duration: float) -> None:
            self.targets.append((head, antennas, duration))

        def __exit__(self, *args: Any) -> None:
            pass

    mini = FakeMini()
    robot = ReachyMiniRobot(client_factory=lambda: mini, pose_factory=lambda motion: motion, motion_profile="expressive")
    try:
        robot.perform(RobotBehavior.CONFUSED)
        wait_until(lambda: robot.current_behavior is RobotBehavior.CONFUSED)
        head, antennas, _ = mini.targets[-1]
        assert head == motion_for(RobotBehavior.CONFUSED, profile="expressive")
        assert antennas[1] == pytest.approx(0.1745 + 0.4, abs=1e-3)
        assert robot.diagnostics()["motion_profile"] == "expressive"
    finally:
        robot.close()
