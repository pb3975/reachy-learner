from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from reachy_learning.config import Settings
from reachy_learning.lessons import LessonEngine
from reachy_learning.presentation import (
    PresentationCoordinator,
    PresentationLifecycle,
)
from reachy_learning.progress import ProgressDatabase
from reachy_learning.robot.behaviors import RobotBehavior
from reachy_learning.robot.mock import MockRobot
from reachy_learning.speech.output import BrowserTextOrAudio
from reachy_learning.speech.voice import VoiceProfile
from reachy_learning.web.app import create_app


def make_coordinator(
    *, clock=lambda: 0.0, watchdog_seconds: float = 5.0
) -> tuple[PresentationCoordinator, MockRobot, BrowserTextOrAudio]:
    robot = MockRobot()
    speech = BrowserTextOrAudio()
    coordinator = PresentationCoordinator(
        robot=robot,
        speech_output=speech,
        voice_profile=VoiceProfile(),
        watchdog_seconds=watchdog_seconds,
        clock=clock,
    )
    return coordinator, robot, speech


def test_child_friendly_voice_defaults_validate_and_serialize() -> None:
    profile = VoiceProfile()

    assert profile.public_dict() == {
        "id": "child-friendly-en-v1",
        "locale": "en-US",
        "preferred_voice_name": None,
        "rate": 0.82,
        "pitch": 1.05,
        "volume": 1.0,
    }
    for changes, message in [
        ({"profile_id": "Not valid"}, "profile ID"),
        ({"locale": ""}, "locale"),
        ({"locale": "not a locale!"}, "locale"),
        ({"rate": 0.0}, "rate"),
        ({"pitch": 2.1}, "pitch"),
        ({"volume": 1.1}, "volume"),
        ({"rate": True}, "rate"),
    ]:
        with pytest.raises(ValueError, match=message):
            VoiceProfile(**changes)


def test_voice_profile_environment_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REACHY_BUDDY_VOICE_NAME", "Exact Local Voice")
    monkeypatch.setenv("REACHY_BUDDY_VOICE_LOCALE", "en-GB")
    monkeypatch.setenv("REACHY_BUDDY_VOICE_RATE", "0.76")
    monkeypatch.setenv("REACHY_BUDDY_VOICE_PITCH", "1.1")
    monkeypatch.setenv("REACHY_BUDDY_VOICE_VOLUME", "0.9")

    profile = Settings.from_environment().voice_profile

    assert profile.preferred_voice_name == "Exact Local Voice"
    assert profile.public_dict() == {
        "id": "child-friendly-en-v1",
        "locale": "en-GB",
        "preferred_voice_name": "Exact Local Voice",
        "rate": 0.76,
        "pitch": 1.1,
        "volume": 0.9,
    }


def test_presentation_shape_order_and_single_active_dequeue() -> None:
    coordinator, robot, speech = make_coordinator()
    first = coordinator.enqueue(
        kind="question",
        spoken_text="What is one plus one?",
        display_text="What is one plus one?",
        robot_behavior=RobotBehavior.LISTEN,
    )
    second = coordinator.enqueue(
        kind="hint",
        spoken_text="Count two blocks.",
        display_text="Count two blocks.",
        robot_behavior=RobotBehavior.ENCOURAGE,
    )

    assert first.public_dict() == {
        "revision": 1,
        "kind": "question",
        "spoken_text": "What is one plus one?",
        "display_text": "What is one plus one?",
        "text": "What is one plus one?",
        "robot_behavior": RobotBehavior.LISTEN,
        "voice_profile_id": "child-friendly-en-v1",
        "lifecycle": PresentationLifecycle.QUEUED,
    }
    assert coordinator.snapshot()["queue_depth"] == 1
    assert speech.latest_text == first.spoken_text
    assert robot.behavior_log == [RobotBehavior.LISTEN]

    coordinator.acknowledge(revision=1, action="start", client_id="display-a")
    coordinator.acknowledge(revision=1, action="complete", client_id="display-a")

    assert coordinator.active == second
    assert coordinator.snapshot()["queue_depth"] == 0
    assert speech.latest_text == second.spoken_text
    assert robot.behavior_log == [RobotBehavior.LISTEN, RobotBehavior.ENCOURAGE]


def test_lifecycle_duplicate_stale_owner_and_repeat_semantics(tmp_path: Path) -> None:
    engine = LessonEngine(
        database=ProgressDatabase(tmp_path / "presentation.db"),
        robot=MockRobot(),
        speech_output=BrowserTextOrAudio(),
    )
    started = engine.start()
    revision = started["presentation"]["active"]["revision"]

    assert engine.acknowledge_presentation(
        revision=revision, action="start", client_id="display-a"
    )["accepted"]
    with pytest.raises(ValueError, match="another display"):
        engine.acknowledge_presentation(
            revision=revision, action="pause", client_id="display-b"
        )
    engine.acknowledge_presentation(
        revision=revision, action="pause", client_id="display-a"
    )
    assert engine.snapshot()["presentation"]["active"]["lifecycle"] == "paused"
    engine.acknowledge_presentation(
        revision=revision, action="resume", client_id="display-a"
    )
    engine.acknowledge_presentation(
        revision=revision, action="complete", client_id="display-a"
    )
    duplicate = engine.acknowledge_presentation(
        revision=revision, action="complete", client_id="display-a"
    )
    assert duplicate == {"accepted": False, "duplicate": True, "stale": False}

    repeated = engine.repeat()
    repeated_revision = repeated["presentation"]["active"]["revision"]
    assert repeated_revision == revision + 1
    assert repeated["presentation"]["active"]["spoken_text"] == started["lesson_event"]["spoken_text"]
    stale = engine.acknowledge_presentation(
        revision=revision, action="complete", client_id="display-a"
    )
    assert stale == {"accepted": False, "duplicate": False, "stale": True}
    assert engine.snapshot()["presentation"]["active"]["revision"] == repeated_revision


def test_replacement_interrupts_old_revision_and_keeps_contract_aligned(tmp_path: Path) -> None:
    engine = LessonEngine(
        database=ProgressDatabase(tmp_path / "replacement.db"),
        robot=MockRobot(),
        speech_output=BrowserTextOrAudio(),
    )
    first = engine.start("ada", "phonics")
    old_revision = first["lesson_event"]["revision"]
    second = engine.hint()

    event = second["presentation"]["active"]
    assert event["revision"] == old_revision + 1
    assert event == second["lesson_event"]
    assert event["spoken_text"] == event["display_text"] == second["speech"]["text"]
    assert event["revision"] == second["speech"]["revision"]
    assert event["robot_behavior"] == second["robot_behavior"]
    assert second["presentation"]["last_interruption"] == {
        "revision": old_revision,
        "reason": "replaced_by_new_revision",
    }


def test_watchdog_and_browser_error_release_input_without_deadlock() -> None:
    now = [0.0]
    coordinator, _, _ = make_coordinator(clock=lambda: now[0], watchdog_seconds=2)
    coordinator.enqueue(
        kind="question",
        spoken_text="Say two.",
        display_text="Say two.",
        robot_behavior=RobotBehavior.LISTEN,
    )
    assert coordinator.input_gated
    now[0] = 2.1
    assert not coordinator.input_gated
    assert coordinator.active is not None
    assert coordinator.active.lifecycle is PresentationLifecycle.COMPLETED
    assert "watchdog" in coordinator.snapshot()["last_error"]["detail"]

    replacement = coordinator.enqueue(
        kind="question",
        spoken_text="Say three.",
        display_text="Say three.",
        robot_behavior=RobotBehavior.LISTEN,
        replace_active=True,
    )
    error = coordinator.acknowledge(
        revision=replacement.revision,
        action="error",
        client_id="display-a",
        detail="speech API absent",
    )
    assert error.accepted
    assert not coordinator.input_gated
    assert coordinator.snapshot()["last_error"]["detail"] == "speech API absent"


def test_pause_suspends_server_watchdog_until_resume() -> None:
    now = [0.0]
    coordinator, _, _ = make_coordinator(clock=lambda: now[0], watchdog_seconds=2)
    event = coordinator.enqueue(
        kind="question",
        spoken_text="Say two.",
        display_text="Say two.",
        robot_behavior=RobotBehavior.LISTEN,
    )
    coordinator.acknowledge(
        revision=event.revision, action="start", client_id="display-a"
    )
    now[0] = 1.0
    coordinator.acknowledge(
        revision=event.revision, action="pause", client_id="display-a"
    )

    now[0] = 100.0
    paused = coordinator.snapshot()
    assert paused["active"]["lifecycle"] == "paused"
    assert coordinator.input_gated
    assert paused["last_error"] is None

    coordinator.acknowledge(
        revision=event.revision, action="resume", client_id="display-a"
    )
    now[0] = 101.9
    assert coordinator.input_gated
    now[0] = 102.1
    assert not coordinator.input_gated
    assert coordinator.active is not None
    assert coordinator.active.lifecycle is PresentationLifecycle.COMPLETED


def test_watchdog_expiry_activates_queued_successor() -> None:
    now = [0.0]
    coordinator, robot, speech = make_coordinator(
        clock=lambda: now[0], watchdog_seconds=2
    )
    first = coordinator.enqueue(
        kind="question",
        spoken_text="First question.",
        display_text="First question.",
        robot_behavior=RobotBehavior.LISTEN,
    )
    second = coordinator.enqueue(
        kind="hint",
        spoken_text="Queued hint.",
        display_text="Queued hint.",
        robot_behavior=RobotBehavior.ENCOURAGE,
    )
    assert coordinator.active == first
    assert coordinator.snapshot()["queue_depth"] == 1

    now[0] = 2.1
    recovered = coordinator.snapshot()

    assert recovered["active"] == second.public_dict()
    assert recovered["queue_depth"] == 0
    assert recovered["last_error"]["revision"] == first.revision
    assert speech.latest_text == second.spoken_text
    assert robot.behavior_log == [RobotBehavior.LISTEN, RobotBehavior.ENCOURAGE]


def test_server_gates_answer_and_stt_until_terminal_ack(tmp_path: Path) -> None:
    app = create_app(Settings(database_path=tmp_path / "gating.db"))
    with TestClient(app) as client:
        started = client.post(
            "/api/session/start?developer=true", json={"learner": "ada"}
        ).json()
        revision = started["presentation"]["active"]["revision"]
        expected = started["question"]["expected_answer"]

        blocked = client.post("/api/answer", json={"answer": expected})
        blocked_stt = client.post(
            "/api/stt/transcribe",
            files={"audio": ("answer.webm", b"audio", "audio/webm")},
        )
        assert blocked.status_code == blocked_stt.status_code == 409

        client.post(
            "/api/presentation/ack",
            json={
                "revision": revision,
                "action": "error",
                "client_id": "display-a",
                "detail": "test fallback",
                "resolved_voice": {"selection": "browser_default"},
            },
        ).raise_for_status()
        answered = client.post(
            "/api/answer?developer=true", json={"answer": expected}
        )
        assert answered.status_code == 200
        assert answered.json()["latest_result"] is True
