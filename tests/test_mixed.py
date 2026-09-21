from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from reachy_learning.config import Settings
from reachy_learning.curriculum.math import MathQuestionGenerator
from reachy_learning.lessons import LessonEngine, MixedLessonPlan, SessionState
from reachy_learning.lessons.mixed import MixedSessionCoordinator
from reachy_learning.progress import ProgressDatabase
from reachy_learning.robot.behaviors import RobotBehavior
from reachy_learning.robot.mock import MockRobot
from reachy_learning.speech.output import BrowserTextOrAudio
from reachy_learning.web.app import create_app


def make_engine(
    database_path: Path,
) -> tuple[LessonEngine, MockRobot, BrowserTextOrAudio]:
    robot = MockRobot()
    speech = BrowserTextOrAudio()
    return (
        LessonEngine(
            database=ProgressDatabase(database_path),
            robot=robot,
            speech_output=speech,
            random_seed=31,
        ),
        robot,
        speech,
    )


def compact_plan(**changes: object) -> MixedLessonPlan:
    values: dict[str, object] = {
        "math_items": 1,
        "phonics_items": 1,
        "asl_items": 1,
        "review_items": 3,
        "seed": 13,
        "breaks_after": ("phonics",),
    }
    values.update(changes)
    return MixedLessonPlan(**values)  # type: ignore[arg-type]


def finish_api_presentation(client: TestClient, state: dict) -> dict:
    return client.post(
        "/api/presentation/ack?developer=true",
        json={
            "revision": state["presentation"]["active"]["revision"],
            "action": "error",
            "client_id": "mixed-test-display",
            "detail": "test browser fallback",
        },
    ).json()


def test_mixed_plan_defaults_bounds_and_clear_validation() -> None:
    plan = MixedLessonPlan()

    assert plan.public_dict() == {
        "math_items": 2,
        "phonics_items": 2,
        "asl_items": 2,
        "review_items": 3,
        # No pinned seed: the plan follows the session's own seed.
        "seed": None,
        "breaks_after": ["phonics"],
        # Geography is an optional segment: zero items keeps the classic adventure.
        "geography_items": 0,
        "segment_lengths": {"math": 2, "phonics": 2, "geography": 0, "asl": 2, "review": 3},
    }
    assert MixedLessonPlan(breaks_after=["math", "asl"]).breaks_after == (
        "math",
        "asl",
    )

    with pytest.raises(ValueError, match="math_items must be between 1 and 10"):
        MixedLessonPlan(math_items=0)
    with pytest.raises(ValueError, match="review_items must be between 0 and 10"):
        MixedLessonPlan(review_items=11)
    with pytest.raises(ValueError, match="seed must be an integer"):
        MixedLessonPlan(seed=True)
    with pytest.raises(ValueError, match="duplicate"):
        MixedLessonPlan(breaks_after=("math", "math"))
    with pytest.raises(ValueError, match="must follow"):
        MixedLessonPlan(breaks_after=("phonics", "math"))
    with pytest.raises(ValueError, match="unknown segment"):
        MixedLessonPlan(breaks_after=("snack",))
    with pytest.raises(ValueError, match="Unknown mixed plan field"):
        MixedLessonPlan.from_mapping({"math_items": 2, "mystery": 4})


def test_exact_core_order_and_configured_lengths(tmp_path: Path) -> None:
    engine, robot, _ = make_engine(tmp_path / "order.db")
    plan = compact_plan(
        math_items=2,
        phonics_items=1,
        asl_items=2,
        review_items=0,
        breaks_after=(),
    )

    state = engine.start("ada", "mixed", plan)
    assert state["state"] is SessionState.SEGMENT_TRANSITION
    state = engine.continue_lesson()
    assert state["active_domain"] == "math"
    state = engine.skip()
    assert state["active_domain"] == "math"
    state = engine.skip()
    assert state["state"] is SessionState.SEGMENT_TRANSITION
    state = engine.continue_lesson()
    assert state["active_domain"] == "phonics"
    state = engine.skip()
    state = engine.continue_lesson()
    assert state["active_domain"] == "asl"
    state = engine.skip()
    state = engine.skip()
    assert state["state"] is SessionState.REVIEW_INTRODUCTION
    state = engine.continue_lesson()

    assert state["state"] is SessionState.SESSION_SUMMARY
    assert state["mixed_summary"]["segments"]["completed"] == {
        "math": 2,
        "phonics": 1,
        "geography": 0,
        "asl": 2,
        "review": 0,
    }
    segment_starts = [
        item["segment"]
        for item in state["event_log"]
        if item["event"] == "segment_started"
    ]
    assert segment_starts == ["math", "phonics", "asl"]
    assert robot.behavior_log.count(RobotBehavior.CELEBRATE) >= 4


def _deterministic_run(database_path: Path) -> tuple[list[str], list[str]]:
    engine, _, _ = make_engine(database_path)
    plan = compact_plan(math_items=2, phonics_items=1, asl_items=2)
    state = engine.start("ada", "mixed", plan)
    state = engine.continue_lesson()
    core_ids = [state["question"]["id"]]
    state = engine.skip()
    core_ids.append(state["question"]["id"])
    state = engine.submit_answer(state["question"]["expected_answer"])
    state = engine.continue_lesson()
    core_ids.append(state["question"]["id"])
    engine.hint()
    state = engine.submit_answer(state["question"]["expected_answer"])
    state = engine.continue_lesson()
    core_ids.append(state["asl_card"]["id"])
    state = engine.confirm_asl_practice(state["asl_card"]["id"])
    core_ids.append(state["asl_card"]["id"])
    state = engine.skip()
    return core_ids, [item["identity"] for item in state["review_queue"]]


def test_fixed_plan_seed_and_actions_repeat_core_and_review_order(
    tmp_path: Path,
) -> None:
    first = _deterministic_run(tmp_path / "first.db")
    second = _deterministic_run(tmp_path / "second.db")

    assert first == second
    assert first[1] == [
        "math:math-0001",
        "phonics:phonics-0001",
        "asl:asl-fingerspelling-b",
    ]


def test_review_eligibility_deduplicates_stable_identity_and_preserves_order() -> None:
    coordinator = MixedSessionCoordinator(compact_plan(review_items=3))
    generator = MathQuestionGenerator(seed=2)
    first = generator.next_question()
    second = generator.next_question()
    first_record = coordinator.record_shown("math", first)
    assert coordinator.record_shown("math", first) is first_record
    second_record = coordinator.record_shown("math", second)
    first_record.hinted = True
    first_record.incorrect = True
    second_record.skipped = True

    coordinator.prepare_review()

    assert [record.identity for record in coordinator.review_queue] == [
        "math:math-0001",
        "math:math-0002",
    ]
    assert coordinator.review_queue[0].public_dict()["reasons"] == [
        "incorrect",
        "hinted",
    ]


def test_empty_and_short_review_queues_finish_without_filler(tmp_path: Path) -> None:
    empty, _, _ = make_engine(tmp_path / "empty.db")
    state = empty.start("ada", "mixed", compact_plan(review_items=5, breaks_after=()))
    state = empty.continue_lesson()
    state = empty.submit_answer(state["question"]["expected_answer"])
    state = empty.continue_lesson()
    state = empty.submit_answer(state["question"]["expected_answer"])
    state = empty.continue_lesson()
    state = empty.confirm_asl_practice(state["asl_card"]["id"])
    assert state["review_queue"] == []
    assert empty.continue_lesson()["state"] is SessionState.SESSION_SUMMARY

    short, _, _ = make_engine(tmp_path / "short.db")
    state = short.start("ada", "mixed", compact_plan(review_items=5, breaks_after=()))
    state = short.continue_lesson()
    state = short.skip()
    state = short.continue_lesson()
    state = short.submit_answer(state["question"]["expected_answer"])
    state = short.continue_lesson()
    state = short.confirm_asl_practice(state["asl_card"]["id"])
    assert len(state["review_queue"]) == 1
    state = short.continue_lesson()
    state = short.submit_answer(state["question"]["expected_answer"])
    assert state["mixed_summary"]["segments"]["completed"]["review"] == 1


def test_break_and_transition_actions_are_gated_and_continue_is_idempotent(
    tmp_path: Path,
) -> None:
    engine, _, _ = make_engine(tmp_path / "break.db")
    state = engine.start("ada", "mixed", compact_plan(breaks_after=("math",)))
    with pytest.raises(RuntimeError, match="not waiting for an answer"):
        engine.submit_answer("1")
    with pytest.raises(RuntimeError, match="not waiting for learner input"):
        engine.skip()

    state = engine.continue_lesson()
    math_id = state["question"]["id"]
    state = engine.skip()
    assert state["state"] is SessionState.BREAK
    assert state["question"] is None
    assert state["asl_card"] is None
    repeated = engine.repeat()
    assert repeated["state"] is SessionState.BREAK
    assert repeated["lesson_event"]["kind"] == "break"

    continued = engine.continue_lesson()
    assert continued["active_domain"] == "phonics"
    phonics_id = continued["question"]["id"]
    duplicate = engine.continue_lesson()
    assert duplicate["state"] is SessionState.WAITING_FOR_ANSWER
    assert duplicate["question"]["id"] == phonics_id
    assert duplicate["segment_progress"]["completed"]["math"] == 1
    assert duplicate["review_queue"] == []
    assert math_id != phonics_id


def test_all_mixed_spoken_events_match_display_revision(tmp_path: Path) -> None:
    engine, _, _ = make_engine(tmp_path / "speech.db")
    states = [engine.start("ada", "mixed", compact_plan(breaks_after=("math",)))]
    states.append(engine.continue_lesson())
    states.append(engine.hint())
    states.append(engine.skip())
    states.append(engine.continue_lesson())
    states.append(engine.skip())
    states.append(engine.continue_lesson())
    states.append(engine.skip())
    states.append(engine.continue_lesson())
    states.append(engine.skip())

    for state in states:
        assert state["speech"]["text"] == state["lesson_event"]["text"]
        assert state["speech"]["revision"] == state["lesson_event"]["revision"]
        assert state["lesson_event"] == state["presentation"]["active"]
        assert state["lesson_event"]["spoken_text"] == state["lesson_event"]["display_text"]
        assert state["lesson_event"]["robot_behavior"] == state["robot_behavior"]


def test_review_reuses_scored_and_manual_persistence_semantics(tmp_path: Path) -> None:
    database_path = tmp_path / "semantics.db"
    engine, _, _ = make_engine(database_path)
    state = engine.start("ada", "mixed", compact_plan(breaks_after=()))
    state = engine.continue_lesson()
    state = engine.submit_answer("wrong")
    state = engine.continue_lesson()
    state = engine.submit_answer(state["question"]["expected_answer"])
    state = engine.continue_lesson()
    state = engine.skip()
    state = engine.continue_lesson()

    assert state["active_domain"] == "math"
    state = engine.submit_answer(state["question"]["expected_answer"])
    assert state["active_domain"] == "asl"
    state = engine.confirm_asl_practice(state["asl_card"]["id"])

    summary = state["mixed_summary"]
    assert summary["scored"]["math"] == {"attempts": 2, "correct_attempts": 1}
    assert summary["scored"]["phonics"] == {"attempts": 1, "correct_attempts": 1}
    assert summary["self_reported_practice"]["asl"] == {
        "manual_practice_count": 1,
        "skip_count": 1,
    }
    assert summary["review"]["items_completed"] == {
        "scored_attempt": 1,
        "self_reported_practice": 1,
        "total": 2,
    }
    assert "correct" not in summary["self_reported_practice"]["asl"]
    assert "accuracy" not in summary

    with sqlite3.connect(database_path) as connection:
        attempts = connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]
        practices = connection.execute(
            "SELECT COUNT(*), MIN(outcome) FROM practice_completions"
        ).fetchone()
    assert attempts == 3
    assert practices == (1, "self_reported")


def test_complete_and_early_stop_summaries_persist_once_across_restart(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "summary.db"
    engine, _, _ = make_engine(database_path)
    state = engine.start("ada", "mixed", compact_plan(review_items=0))
    state = engine.continue_lesson()
    state = engine.skip()
    state = engine.continue_lesson()
    state = engine.skip()
    assert state["state"] is SessionState.BREAK
    stopped = engine.stop()
    stopped_again = engine.stop()

    assert stopped_again["mixed_summary"] == stopped["mixed_summary"]
    assert stopped["mixed_summary"]["stopped_early"] is True
    assert stopped["mixed_summary"]["segments"]["completed"] == {
        "math": 1,
        "phonics": 1,
        "geography": 0,
        "asl": 0,
        "review": 0,
    }
    persisted = ProgressDatabase(database_path).get_mixed_session_summaries("ada")
    assert len(persisted) == 1
    assert persisted[0]["completion_status"] == "stopped_early"
    assert persisted[0]["summary"] == stopped["mixed_summary"]


def test_parent_api_reconstructs_completed_demo_summary_after_restart(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "restart.db"
    payload = {
        "learner": "demo-child",
        "lesson_type": "mixed",
        "plan": {
            "math_items": 1,
            "phonics_items": 1,
            "asl_items": 1,
            "review_items": 0,
            "seed": 4,
            "breaks_after": [],
        },
    }
    first_app = create_app(Settings(database_path=database_path))
    with TestClient(first_app) as client:
        state = client.post("/api/session/start?developer=true", json=payload).json()
        finish_api_presentation(client, state)
        state = client.post("/api/session/continue?developer=true").json()
        finish_api_presentation(client, state)
        state = client.post("/api/control/skip?developer=true").json()
        finish_api_presentation(client, state)
        state = client.post("/api/session/continue?developer=true").json()
        finish_api_presentation(client, state)
        state = client.post("/api/control/skip?developer=true").json()
        finish_api_presentation(client, state)
        asl = client.post("/api/session/continue?developer=true").json()
        finish_api_presentation(client, asl)
        state = client.post(
            "/api/asl/confirm?developer=true",
            json={"activity_id": asl["asl_card"]["id"]},
        ).json()
        finish_api_presentation(client, state)
        completed = client.post("/api/session/continue?developer=true").json()
    assert completed["mixed_summary"]["completed_normally"] is True

    restarted_app = create_app(Settings(database_path=database_path))
    with TestClient(restarted_app) as client:
        reconstructed = client.get("/api/state?developer=true").json()

    assert reconstructed["state"] == "IDLE"
    assert len(reconstructed["mixed_session_summaries"]) == 1
    assert reconstructed["mixed_session_summaries"][0]["summary"] == completed[
        "mixed_summary"
    ]


def test_additive_migration_accepts_current_main_database(tmp_path: Path) -> None:
    database_path = tmp_path / "existing.db"
    with sqlite3.connect(database_path) as connection:
        connection.executescript(
            """
            CREATE TABLE learners (
                id INTEGER PRIMARY KEY, slug TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE TABLE skills (
                id INTEGER PRIMARY KEY, domain TEXT NOT NULL,
                slug TEXT NOT NULL UNIQUE, display_name TEXT NOT NULL
            );
            CREATE TABLE skill_progress (
                learner_id INTEGER NOT NULL REFERENCES learners(id),
                skill_id INTEGER NOT NULL REFERENCES skills(id),
                attempts INTEGER NOT NULL DEFAULT 0,
                correct_attempts INTEGER NOT NULL DEFAULT 0,
                mastery_score REAL NOT NULL DEFAULT 0,
                last_practiced TEXT,
                PRIMARY KEY (learner_id, skill_id)
            );
            CREATE TABLE session_history (
                id INTEGER PRIMARY KEY,
                learner_id INTEGER NOT NULL REFERENCES learners(id),
                lesson_type TEXT NOT NULL, started_at TEXT NOT NULL,
                ended_at TEXT, attempts INTEGER NOT NULL DEFAULT 0,
                correct_attempts INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE attempts (
                id INTEGER PRIMARY KEY,
                session_id INTEGER NOT NULL REFERENCES session_history(id),
                skill_id INTEGER NOT NULL REFERENCES skills(id),
                question_id TEXT NOT NULL, prompt TEXT NOT NULL,
                expected_answer TEXT NOT NULL, submitted_answer TEXT NOT NULL,
                correct INTEGER NOT NULL, created_at TEXT NOT NULL
            );
            CREATE TABLE practice_completions (
                id INTEGER PRIMARY KEY,
                learner_id INTEGER NOT NULL REFERENCES learners(id),
                session_id INTEGER NOT NULL REFERENCES session_history(id),
                activity_id TEXT NOT NULL, letter TEXT NOT NULL,
                confirmation_method TEXT NOT NULL,
                outcome TEXT NOT NULL, practiced_at TEXT NOT NULL,
                UNIQUE (session_id, activity_id)
            );
            """
        )

    ProgressDatabase(database_path)

    with sqlite3.connect(database_path) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert "mixed_session_data" in tables
    assert "attempts" in tables
    assert "practice_completions" in tables


def test_mixed_api_defaults_validation_and_ui_control_contract(tmp_path: Path) -> None:
    app = create_app(Settings(database_path=tmp_path / "web.db"))
    with TestClient(app) as client:
        default_session = client.post(
            "/api/session/start?developer=true", json={"learner": "grace"}
        ).json()
        assert default_session["lesson_type"] == "math"
        client.post("/api/session/stop")

        started = client.post(
            "/api/session/start?developer=true",
            json={"learner": "grace", "lesson_type": "mixed"},
        ).json()
        assert started["mixed_plan"]["segment_lengths"] == {
            "math": 2,
            "phonics": 2,
            "geography": 0,
            "asl": 2,
            "review": 3,
        }
        assert client.get("/api/state").json()["mixed_plan"] is None

        invalid = client.post(
            "/api/session/start",
            json={
                "learner": "grace",
                "lesson_type": "mixed",
                "plan": {"math_items": 99},
            },
        )
        assert invalid.status_code == 422
        coerced = client.post(
            "/api/session/start",
            json={
                "learner": "grace",
                "lesson_type": "mixed",
                "plan": {"math_items": "2"},
            },
        )
        assert coerced.status_code == 422

        child_html = client.get("/child").text
        child_script = client.get("/static/child.js").text
        console_html = client.get("/console").text
        console_script = client.get("/static/console.js").text
        styles = client.get("/static/styles.css").text
        assert 'data-start-lesson="mixed"' in child_html
        assert 'id="continue"' in child_html
        assert 'id="activity-content"' in child_html
        assert "PAUSE_STATES" in child_script
        assert "answerSubmit.disabled = !scoredReady" in child_script
        assert "continueButton.disabled = !transition || !inputReady" in child_script
        assert "discardActiveRecording" in child_script
        assert 'document.body.classList.toggle("asl-active"' in child_script
        assert "[hidden] { display: none !important; }" in styles
        assert "@media (max-height: 800px)" in styles
        assert 'data-lesson="mixed"' in console_html
        assert 'id="mixed-summaries"' in console_html
        assert "Manual ASL practice" in console_script
        assert "resultLabel(data)" in console_script
