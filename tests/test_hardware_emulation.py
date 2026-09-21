from __future__ import annotations

import json
from pathlib import Path
import time
from zipfile import ZipFile
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from reachy_learning.asl.simulated import SimulatedASLInput
from reachy_learning.config import Settings
from reachy_learning.display.emulator import ConnectionLifecycle, DeviceHub
from reachy_learning.display.mapper import frame_from_snapshot
from reachy_learning.display.protocol import (
    MAX_MESSAGE_BYTES,
    DeviceAction,
    DeviceFrame,
    DeviceLifecycle,
    DeviceMode,
    FrameKind,
    PROTOCOL_VERSION,
    TouchActionMessage,
    parse_client_message,
)
from reachy_learning.lessons import LessonEngine
from reachy_learning.progress import ProgressDatabase
from reachy_learning.robot.behaviors import RobotBehavior
from reachy_learning.robot.mock import MockRobot
from reachy_learning.speech.fake import (
    FakeMicrophoneState,
    FakeReachyMicrophone,
    FakeReachySpeaker,
    FakeSpeakerState,
    FixtureSpeechToText,
)
from reachy_learning.speech.output import BrowserTextOrAudio
from reachy_learning.web.app import create_app


def finish_presentation(client: TestClient, state: dict) -> dict:
    return client.post(
        "/api/presentation/ack?developer=true",
        json={
            "revision": state["presentation"]["active"]["revision"],
            "action": "error",
            "client_id": "hardware-test-browser",
            "detail": "deterministic test completion",
        },
    ).json()


def receive_type(socket, expected: str) -> dict:
    for _ in range(8):
        message = socket.receive_json()
        if message["type"] == expected:
            return message
    raise AssertionError(f"Did not receive {expected}")


def receive_diagnostic(socket, lifecycle: str) -> dict:
    for _ in range(24):
        message = socket.receive_json()
        if message["type"] == "diagnostic" and message["lifecycle"] == lifecycle:
            return message
    raise AssertionError(f"Did not receive diagnostic lifecycle {lifecycle}")


def hello(socket, client_id: str, mode: str = "touch") -> dict:
    socket.send_json(
        {
            "protocol_version": PROTOCOL_VERSION,
            "type": "hello",
            "client_id": client_id,
            "mode": mode,
        }
    )
    return receive_type(socket, "frame")


def test_protocol_is_strict_bounded_versioned_and_html_free() -> None:
    valid = {
        "protocol_version": 1,
        "type": "action",
        "action_id": "touch-1",
        "revision": 4,
        "action": "hint",
    }
    parsed = parse_client_message(json.dumps(valid))
    assert isinstance(parsed, TouchActionMessage)
    assert parsed.action is DeviceAction.HINT

    for change in (
        {"protocol_version": 2},
        {"unknown": "field"},
        {"revision": -1},
        {"revision": "4"},
        {"action": "grade_answer"},
        {"lesson_type": "math"},
    ):
        with pytest.raises(ValueError):
            parse_client_message(json.dumps({**valid, **change}))
    with pytest.raises(ValueError, match="exceeds"):
        parse_client_message(" " * (MAX_MESSAGE_BYTES + 1))
    with pytest.raises(ValueError, match="valid UTF-8 JSON"):
        parse_client_message(
            '{"protocol_version":1,"protocol_version":1,"type":"hello",'
            '"client_id":"duplicate-test","mode":"touch"}'
        )
    with pytest.raises(ValidationError, match="HTML"):
        DeviceFrame(
            revision=1,
            kind=FrameKind.QUESTION,
            lifecycle=DeviceLifecycle.QUEUED,
            spoken_text="Safe",
            display_text="<b>unsafe</b>",
            robot_behavior=RobotBehavior.LISTEN,
        )


def test_frame_mapper_covers_canonical_states_without_answers_or_paths(tmp_path: Path) -> None:
    engine = LessonEngine(
        database=ProgressDatabase(tmp_path / "frames.db"),
        robot=MockRobot(),
        speech_output=BrowserTextOrAudio(),
    )
    idle = frame_from_snapshot(engine.snapshot(developer=False), enabled_lessons=("math", "asl"))
    assert idle.kind is FrameKind.LESSON_CHOICE
    assert idle.available_lessons == ["math", "asl"]

    question_state = engine.start("frame-child", "math")
    question = frame_from_snapshot(question_state, enabled_lessons=("math",))
    assert question.kind is FrameKind.QUESTION
    assert question.revision == question_state["lesson_event"]["revision"]
    assert question.spoken_text == question.display_text
    wire = question.model_dump_json()
    assert "expected_answer" not in wire
    assert "/static/" not in wire

    engine.presentation.acknowledge(
        revision=question.revision, action="error", client_id="frame-browser"
    )
    hinted = frame_from_snapshot(engine.hint(), enabled_lessons=("math",))
    assert hinted.kind is FrameKind.HINT_FEEDBACK

    engine.stop()
    asl_state = engine.start("frame-child", "asl")
    asl = frame_from_snapshot(asl_state, enabled_lessons=("asl",))
    assert asl.kind is FrameKind.ASL_REFERENCE_CARD
    assert asl.assets == ["asl_letter_a"]
    assert asl.activity and asl.activity.manual_confirmation

    engine.stop()
    mixed = engine.start(
        "frame-child",
        "mixed",
        {"math_items": 1, "phonics_items": 1, "asl_items": 1, "review_items": 0, "seed": 7, "breaks_after": ["math"]},
    )
    transition = frame_from_snapshot(mixed, enabled_lessons=("mixed",))
    assert transition.kind is FrameKind.SEGMENT_TRANSITION
    engine.presentation.acknowledge(revision=transition.revision, action="error", client_id="frame-browser")
    question = engine.continue_lesson()
    engine.presentation.acknowledge(revision=question["lesson_event"]["revision"], action="error", client_id="frame-browser")
    break_state = frame_from_snapshot(engine.skip(), enabled_lessons=("mixed",))
    assert break_state.kind is FrameKind.BREAK

    synthetic = dict(engine.snapshot(developer=False))
    synthetic["presentation"] = {
        **synthetic["presentation"],
        "active": {**synthetic["presentation"]["active"], "kind": "review_introduction"},
    }
    assert frame_from_snapshot(synthetic, enabled_lessons=("mixed",)).kind is FrameKind.REVIEW


def test_display_ack_cannot_release_speech_and_display_only_cannot_act(tmp_path: Path) -> None:
    app = create_app(Settings(database_path=tmp_path / "ownership.db", display_adapter="emulator"))
    with TestClient(app) as client:
        started = client.post("/api/session/start?developer=true", json={"learner": "owner"}).json()
        revision = started["lesson_event"]["revision"]
        with client.websocket_connect("/ws/device") as socket:
            frame = hello(socket, "display-only", "display_only")
            assert frame["frame"]["revision"] == revision
            socket.send_json({"protocol_version": 1, "type": "frame_ack", "revision": revision})
            assert receive_type(socket, "frame_ack_result")["accepted"] is True
            blocked = client.post("/api/answer", json={"answer": started["question"]["expected_answer"]})
            assert blocked.status_code == 409

            socket.send_json({
                "protocol_version": 1, "type": "action", "action_id": "no-touch-1",
                "revision": revision, "action": "stop",
            })
            result = receive_type(socket, "action_result")
            assert result["accepted"] is False
            assert "Display-only" in result["error"]
        assert client.get("/api/state").json()["state"] == "WAITING_FOR_ANSWER"


def test_touch_action_revision_idempotency_disconnect_and_full_resync(tmp_path: Path) -> None:
    app = create_app(Settings(database_path=tmp_path / "actions.db", display_adapter="emulator"))
    with TestClient(app) as client:
        started = client.post("/api/session/start?developer=true", json={"learner": "actions"}).json()
        completed = finish_presentation(client, started)
        revision = completed["lesson_event"]["revision"]
        with client.websocket_connect("/ws/device") as socket:
            synced = hello(socket, "touch-one")
            assert synced["frame"]["revision"] == revision
            message = {"protocol_version": 1, "type": "action", "action_id": "hint-once", "revision": revision, "action": "hint"}
            socket.send_json(message)
            first = receive_type(socket, "action_result")
            assert first["accepted"] is True
            socket.send_json(message)
            duplicate = receive_type(socket, "action_result")
            assert duplicate["accepted"] is False and duplicate["duplicate"] is True
            hint_position = client.get("/api/state?developer=true").json()["hint_position"]
            assert hint_position == 1

            socket.send_json({"protocol_version": 1, "type": "action", "action_id": "stale-once", "revision": revision, "action": "hint"})
            stale = receive_type(socket, "action_result")
            assert stale["stale"] is True
        state_after_disconnect = client.get("/api/state?developer=true").json()
        assert state_after_disconnect["state"] == "WAITING_FOR_ANSWER"
        with client.websocket_connect("/ws/device") as reconnected:
            resync = hello(reconnected, "touch-one")
            assert resync["full_state"] is True
            assert resync["frame"]["revision"] == state_after_disconnect["lesson_event"]["revision"]
            assert client.get("/api/state?developer=true").json()["hint_position"] == 1


def test_device_hub_heartbeat_retry_and_recovery_are_bounded() -> None:
    now = [0.0]
    hub = DeviceHub(stale_seconds=2.0, max_retries=2, clock=lambda: now[0])
    hub.connect("device-a", DeviceMode.TOUCH)
    hub.sent("device-a", 3)
    hub.sent("device-a", 3, retry=True)
    hub.sent("device-a", 3, retry=True)
    hub.sent("device-a", 3, retry=True)
    assert hub.diagnostics()["connections"][0]["retry_count"] == 2
    now[0] = 2.1
    assert hub.diagnostics()["connections"][0]["lifecycle"] == ConnectionLifecycle.STALE.value
    hub.seen("device-a")
    assert hub.diagnostics()["connections"][0]["lifecycle"] == ConnectionLifecycle.RECOVERING.value
    assert hub.acknowledge("device-a", 2)["stale"] is True
    assert hub.acknowledge("device-a", 3)["accepted"] is True
    assert hub.acknowledge("device-a", 3)["duplicate"] is True


def test_superseded_socket_cannot_disconnect_replacement() -> None:
    hub = DeviceHub(stale_seconds=2.0, max_retries=2)
    original = hub.connect("device-a", DeviceMode.TOUCH)
    replacement = hub.connect("device-a", DeviceMode.TOUCH)
    hub.sent("device-a", 4)
    assert hub.acknowledge("device-a", 4)["accepted"] is True

    hub.disconnect("device-a", expected=original)
    assert hub.lifecycle("device-a") is ConnectionLifecycle.CONNECTED

    hub.disconnect("device-a", expected=replacement)
    assert hub.lifecycle("device-a") is ConnectionLifecycle.DISCONNECTED


def test_delayed_display_ack_retries_then_recovers(tmp_path: Path) -> None:
    app = create_app(Settings(
        database_path=tmp_path / "delayed-ack.db",
        display_adapter="emulator",
        device_ack_timeout_seconds=0.05,
        device_heartbeat_seconds=0.2,
        device_stale_seconds=0.6,
        device_retry_limit=2,
    ))
    with TestClient(app) as client:
        with client.websocket_connect("/ws/device") as socket:
            first = hello(socket, "delayed-ack")
            retried = receive_type(socket, "frame")
            assert retried == first
            before_ack = client.get("/api/device/diagnostics").json()["transport"]["connections"][0]
            assert before_ack["retry_count"] >= 1
            socket.send_json({"protocol_version": 1, "type": "frame_ack", "revision": retried["frame"]["revision"]})
            result = receive_type(socket, "frame_ack_result")
            assert result["accepted"] is True
            recovered = client.get("/api/device/diagnostics").json()["transport"]["connections"][0]
            assert recovered["retry_count"] == 0
            assert recovered["lifecycle"] == "connected"


def test_stale_heartbeat_requires_full_resync_ack_before_connected(tmp_path: Path) -> None:
    app = create_app(Settings(
        database_path=tmp_path / "heartbeat-recovery.db",
        display_adapter="emulator",
        device_ack_timeout_seconds=0.5,
        device_heartbeat_seconds=0.05,
        device_stale_seconds=0.15,
    ))
    with TestClient(app) as client:
        with client.websocket_connect("/ws/device") as socket:
            initial = hello(socket, "heartbeat-recovery")
            revision = initial["frame"]["revision"]
            socket.send_json({"protocol_version": 1, "type": "frame_ack", "revision": revision})
            assert receive_type(socket, "frame_ack_result")["lifecycle"] == "connected"

            time.sleep(0.2)
            stale = receive_diagnostic(socket, "stale/timed-out")
            assert client.get("/api/device/diagnostics").json()["transport"]["connections"][0]["lifecycle"] == "stale/timed-out"

            socket.send_json({"protocol_version": 1, "type": "heartbeat", "revision": revision})
            recovering = receive_diagnostic(socket, "recovering")
            resync = receive_type(socket, "frame")
            assert resync["full_state"] is True
            assert resync["frame"]["revision"] == revision
            assert client.get("/api/device/diagnostics").json()["transport"]["connections"][0]["lifecycle"] == "recovering"

            socket.send_json({"protocol_version": 1, "type": "frame_ack", "revision": revision})
            connected = receive_type(socket, "frame_ack_result")
            assert connected["lifecycle"] == "connected"
            assert client.get("/api/device/diagnostics").json()["transport"]["connections"][0]["lifecycle"] == "connected"


def test_fake_speaker_microphone_mutual_exclusion_and_fixture_confirmation(tmp_path: Path) -> None:
    speaker = FakeReachySpeaker(history_limit=8)
    microphone = FakeReachyMicrophone(stt=FixtureSpeechToText(), speaker_active=lambda: speaker.active)
    speaker.set_capture_canceller(microphone.cancel)
    speaker.speak("A bounded prompt")
    assert speaker.state is FakeSpeakerState.QUEUED
    with pytest.raises(RuntimeError, match="speech is active"):
        microphone.start()
    assert speaker.transition("start")
    assert speaker.transition("error")
    assert not speaker.active
    assert speaker.transition("error") is False

    microphone.start()
    assert microphone.state is FakeMicrophoneState.LISTENING
    speaker.speak("Replacement speech")
    assert microphone.state is FakeMicrophoneState.CANCELLED
    assert not (speaker.active and microphone.active)
    assert speaker.transition("start") and speaker.transition("complete")
    microphone.start()
    transcript = microphone.inject(fixture_id="four")
    assert transcript.text == "four"
    assert microphone.consume().text == "four"  # type: ignore[union-attr]

    database = ProgressDatabase(tmp_path / "confirmation.db")
    engine = LessonEngine(database=database, robot=MockRobot(), speech_output=BrowserTextOrAudio())
    state = engine.start("fixture-child", "math")
    assert database.get_progress("fixture-child") == []
    engine.submit_answer(transcript.text)
    assert len(database.get_progress("fixture-child")) == 1
    assert state["question"] is not None


def test_fake_audio_api_owns_lifecycle_releases_gate_and_requires_confirmation(tmp_path: Path) -> None:
    app = create_app(Settings(
        database_path=tmp_path / "fake-audio-api.db",
        speech_output_adapter="fake",
        microphone_adapter="fake",
    ))
    with TestClient(app) as client:
        started = client.post("/api/session/start?developer=true", json={"learner": "fake-audio"}).json()
        browser_ack = client.post("/api/presentation/ack", json={
            "revision": started["lesson_event"]["revision"], "action": "start", "client_id": "browser",
        })
        assert browser_ack.status_code == 409
        assert client.post("/api/emulation/speaker/start").json()["speaker"]["state"] == "speaking"
        assert client.post("/api/emulation/microphone/start").status_code == 409
        timed_out = client.post("/api/emulation/speaker/timeout").json()
        assert timed_out["speaker"]["state"] == "timeout"
        assert timed_out["presentation_acknowledgement"]["accepted"] is True

        assert client.post("/api/emulation/microphone/start").json()["state"] == "listening"
        injected = client.post("/api/emulation/microphone/inject", json={"fixture_id": "four"}).json()
        assert injected["confirmation_required"] is True
        assert client.get("/api/state?developer=true").json()["attempts"] == 0
        confirmation = client.post("/api/emulation/microphone/transcript").json()
        assert confirmation["transcript"]["text"] == "four"
        child_script = client.get("/static/child.js").text
        assert "press Answer if that is right" in child_script
        answered = client.post("/api/answer?developer=true", json={"answer": confirmation["transcript"]["text"]}).json()
        assert answered["attempts"] == 1
        diagnostics = client.get("/api/device/diagnostics").json()
        assert diagnostics["fake_microphone"]["has_pending_transcript"] is False
        assert not (
            diagnostics["fake_speaker"]["state"] in {"queued", "speaking", "paused"}
            and diagnostics["fake_microphone"]["active"]
        )


def test_fake_speaker_watchdog_releases_microphone_gate(tmp_path: Path) -> None:
    app = create_app(Settings(
        database_path=tmp_path / "fake-watchdog.db",
        speech_output_adapter="fake",
        microphone_adapter="fake",
        presentation_watchdog_seconds=0.05,
    ))
    with TestClient(app) as client:
        started = client.post("/api/session/start?developer=true", json={"learner": "watchdog"}).json()
        assert started["presentation"]["active"]["lifecycle"] == "queued"
        assert started["speech"]["revision"] == 1
        time.sleep(0.06)
        microphone = client.post("/api/emulation/microphone/start")
        assert microphone.status_code == 200
        assert microphone.json()["state"] == "listening"
        diagnostics = client.get("/api/device/diagnostics").json()
        assert diagnostics["fake_speaker"]["state"] == "timeout"
        assert diagnostics["fake_microphone"]["state"] == "listening"
        state = client.get("/api/state?developer=true").json()
        assert state["presentation"]["active"]["lifecycle"] == "completed"
        assert "watchdog" in state["presentation"]["last_error"]["detail"].lower()


def test_parent_controls_keep_fake_speaker_and_presentation_synchronized(tmp_path: Path) -> None:
    app = create_app(Settings(
        database_path=tmp_path / "fake-controls.db",
        speech_output_adapter="fake",
        microphone_adapter="fake",
    ))
    with TestClient(app) as client:
        client.post("/api/session/start", json={"learner": "controls"}).raise_for_status()
        client.post("/api/emulation/speaker/start").raise_for_status()

        paused = client.post("/api/presentation/control/pause?developer=true").json()
        assert paused["presentation"]["active"]["lifecycle"] == "paused"
        assert client.get("/api/device/diagnostics").json()["fake_speaker"]["state"] == "paused"

        resumed = client.post("/api/presentation/control/resume?developer=true").json()
        assert resumed["presentation"]["active"]["lifecycle"] == "speaking"
        assert client.get("/api/device/diagnostics").json()["fake_speaker"]["state"] == "speaking"

        stopped = client.post("/api/presentation/control/stop?developer=true").json()
        assert stopped["presentation"]["active"]["lifecycle"] == "interrupted"
        assert client.get("/api/device/diagnostics").json()["fake_speaker"]["state"] == "interrupted"
        microphone = client.post("/api/emulation/microphone/start")
        assert microphone.status_code == 200
        assert microphone.json()["state"] == "listening"


def test_browser_speech_replacement_cancels_active_fake_capture(tmp_path: Path) -> None:
    app = create_app(Settings(
        database_path=tmp_path / "browser-fake-microphone.db",
        speech_output_adapter="browser",
        microphone_adapter="fake",
    ))
    with TestClient(app) as client:
        started = client.post("/api/session/start?developer=true", json={"learner": "browser-owner"}).json()
        revision = started["presentation"]["active"]["revision"]
        client.post("/api/presentation/ack", json={
            "revision": revision, "action": "start", "client_id": "browser-owner",
        }).raise_for_status()
        client.post("/api/presentation/ack", json={
            "revision": revision, "action": "complete", "client_id": "browser-owner",
        }).raise_for_status()
        assert client.post("/api/emulation/microphone/start").json()["state"] == "listening"

        repeated = client.post("/api/control/repeat?developer=true")
        assert repeated.status_code == 200
        assert repeated.json()["presentation"]["active"]["lifecycle"] == "queued"
        diagnostics = client.get("/api/device/diagnostics").json()
        assert diagnostics["fake_microphone"]["state"] == "cancelled"
        assert diagnostics["fake_microphone"]["active"] is False


def test_simulated_asl_is_labeled_and_never_grades_or_records(tmp_path: Path) -> None:
    simulated = SimulatedASLInput()
    observation = simulated.observe("candidate_letter", candidate_letter="a")
    assert observation.simulated is True and observation.candidate_letter == "A"

    database = ProgressDatabase(tmp_path / "simulated-asl.db")
    engine = LessonEngine(database=database, robot=MockRobot(), speech_output=BrowserTextOrAudio())
    state = engine.start("asl-child", "asl")
    before = engine.snapshot(developer=True)
    simulated.observe("candidate_letter", candidate_letter=state["asl_card"]["letter"])
    after = engine.snapshot(developer=True)
    assert after["practice_count"] == before["practice_count"] == 0
    assert after["progress"] == []
    assert database.get_practice_completions("asl-child") == []


def test_emulation_configuration_validation_and_export_exclusion(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="display_adapter"):
        Settings(display_adapter="mqtt")
    with pytest.raises(ValueError, match="loopback"):
        Settings(host="0.0.0.0")
    with pytest.raises(ValueError, match="stale_seconds"):
        Settings(device_heartbeat_seconds=2, device_stale_seconds=1)

    app = create_app(Settings(database_path=tmp_path / "privacy.db", display_adapter="emulator", asl_input_adapter="simulated"))
    with TestClient(app) as client:
        profiles = client.get("/api/parent/profiles").json()
        learner_id = profiles["active_profile_id"]
        with client.websocket_connect("/ws/device") as socket:
            hello(socket, "private-device-id")
            diagnostics = client.get("/api/device/diagnostics").json()
            assert diagnostics["transport"]["connections"][0]["client_id"] == "private-device-id"
        archive = client.get(f"/api/parent/learners/{learner_id}/export").content
    with ZipFile(BytesIO(archive)) as exported:
        content = "\n".join(exported.read(name).decode("utf-8") for name in exported.namelist())
    assert "private-device-id" not in content
    assert "simulated_asl" not in content
    assert "device" not in exported.namelist()
